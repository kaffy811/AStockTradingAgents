"""Opt-in R3 composition. No app.main import, SDK fallback or allowance creation."""
from __future__ import annotations

import asyncio
import hashlib
from typing import Awaitable, Callable
from uuid import UUID

import httpx

from .api import RuntimeFailure
from .contracts import ChatRequest
from .beta_source_application import BetaSourceSlice, _compose_beta_source_slice
from .beta_source_store import BetaCaptureStore, BetaClosePackets
from .gemini_trial import GeminiTrialCall, SYSTEM
from .model_use import ExternalModelUseGate, restricted_close_request
from .target_trial import TargetTrialBudget
from .trial_budget import TrialError, digest
from .trial_runtime import TrialExplanationRuntime


class SourceRestrictedGeminiCall(GeminiTrialCall):
    budget: TargetTrialBudget
    def __init__(self, budget: TargetTrialBudget, gate: ExternalModelUseGate, *, api_key: str,
                 transport: httpx.AsyncBaseTransport | None=None) -> None:
        if not isinstance(budget,TargetTrialBudget) or not isinstance(gate,ExternalModelUseGate):
            raise TrialError('TARGET_MODEL_COMPONENTS_REQUIRED')
        super().__init__(budget,api_key=api_key,transport=transport)
        if (hashlib.sha256(self._key.encode()).hexdigest()!=budget.policy.credential_sha256
                or hashlib.sha256(SYSTEM.encode()).hexdigest()!=budget.binding.system_prompt_sha256
                or (gate.grant_ref is not None and gate.grant_ref!=budget.binding.external_model_use_ref)):
            raise TrialError('TARGET_CREDENTIAL_PROMPT_OR_USE_CHANGED')
        self.gate=gate

    async def _authorize(self, wire: dict) -> None:
        binding=self.budget.binding
        if self.gate.grant_ref!=binding.external_model_use_ref:
            raise TrialError('MODEL_USE_NOT_CONFIRMED')
        await asyncio.to_thread(self.gate.authorize,owner=self.budget.policy.owner_id,
            snapshot=binding.snapshot_id,packet_sha256=binding.source_packet_sha256,
            parent_review_ref=binding.source_use_review_ref,project=self.budget.policy.project,
            credential_sha256=self.budget.policy.credential_sha256,wire=wire)

    async def _authorize_request(self, owner: UUID, run: UUID, wire: dict) -> None:
        if owner!=self.budget.policy.owner_id:
            raise TrialError('MODEL_USE_OWNER_MISMATCH')
        await self._authorize(wire)

    async def _before_network(self, method: str, payload: dict) -> None:
        if method=='countTokens':
            wire=dict(payload['generateContentRequest'])
            if wire.pop('model',None)!='models/'+self.budget.policy.model:
                raise TrialError('TARGET_RECEIVER_MODEL_CHANGED')
        elif method=='generateContent':
            wire=payload
        else:
            raise TrialError('TARGET_NETWORK_METHOD_NOT_PERMITTED')
        # Revalidate after any wait, separately before countTokens AND generate.
        await self._authorize(wire)
        async with self.budget.sessions() as db,db.begin():
            await self.budget._policy(db)


class PrivateSourceExplanationRuntime(TrialExplanationRuntime):
    model: SourceRestrictedGeminiCall
    source_packets: BetaClosePackets

    async def accept(self, owner: UUID, key: UUID, body: ChatRequest) -> UUID:
        binding=self.model.budget.binding
        if (owner!=self.model.budget.policy.owner_id or key!=binding.idempotency_key
                or digest(body.model_dump(mode='json'))!=binding.turn_request_sha256):
            raise RuntimeFailure(403,'TARGET_REQUEST_NOT_APPROVED')
        return await super().accept(owner,key,body)
    def _build_request(self, context: dict, templates: dict) -> bytes:
        return restricted_close_request(context,templates)

    def _model_archive_context(self) -> dict:
        return {'model_use_ref':self.model.budget.binding.external_model_use_ref,
                'target_binding_sha256':self.model.budget.policy.binding_sha256,
                'request_profile':'restricted_close_selection.v1'}

    async def _before_model(self, row: dict, packet, request: bytes) -> None:
        binding=self.model.budget.binding
        source=self.source_packets.binding(packet)
        if (packet.snapshot_id!=binding.snapshot_id or digest(packet.model_dump(mode='json'))!=binding.source_packet_sha256
                or source.capture_id!=binding.capture_id
                or source.source_use_scope!='private_personal_validation'):
            raise RuntimeFailure(403,'MODEL_USE_SOURCE_BINDING_INVALID')
        try:
            await self.model._authorize_request(row['owner_id'],row['run_id'],self.model.wire_request(request,2048))
        except TrialError as exc:
            raise RuntimeFailure(403,str(exc)) from None


def build_private_model_source_slice(
    store: BetaCaptureStore, authenticate: Callable[..., Awaitable[UUID]], *,
    budget: TargetTrialBudget, use_gate: ExternalModelUseGate, api_key: str,
    transport: httpx.AsyncBaseTransport | None=None,
) -> BetaSourceSlice:
    if store.sessions is not budget.sessions:
        raise TrialError('TARGET_SINGLE_EXECUTION_AUTHORITY_REQUIRED')
    if store.ledger.manifest.profile.source_use_review_ref!=budget.binding.source_use_review_ref:
        raise TrialError('TARGET_PARENT_SOURCE_REVIEW_CHANGED')
    model=SourceRestrictedGeminiCall(budget,use_gate,api_key=api_key,transport=transport)
    result=_compose_beta_source_slice(store,authenticate,
        lambda sessions,master,packets:PrivateSourceExplanationRuntime(sessions,master,model=model,source_packets=packets))
    result.app.title='Panxiao private single-case R3 model acceptance'
    result.app.version='r3-unreleased'
    return result
