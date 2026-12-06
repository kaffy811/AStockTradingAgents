"""Server-owned capture registry; raw re-admission precedes every snapshot read.

Provider counters remain in authority_sessions; captures and V2 snapshots are
stored in the separate acceptance sessions. No inheritance from industry gates.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import hmac
import json
import logging
from types import MappingProxyType
from typing import Literal
from uuid import UUID, NAMESPACE_URL, uuid5

from pydantic import AwareDatetime, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services.industry_source_archive import PrivateSourceArchive
from .api import RuntimeFailure
from .beta_capture import BetaOnceCapture, CaptureError
from .beta_equity_source import BetaEquityAdmission, BetaSourceRejected, parse_original
from .beta_scope import HASH, fingerprint
from .beta_source_tasks import FiniteTaskLedger
from .contracts import StrictModel, StandardDataPacket
from .postgres_runtime import canonical, digest
from .published_sources import AdmittedCloseQuote
from .source_packets import close_packet, owner_hash
from .transactions import write_transaction

log = logging.getLogger(__name__)


class BetaSnapshotRequest(StrictModel):
    capture_id: UUID = Field(strict=False)
    entity_id: str = Field(pattern=r"^CN/(SSE|SZSE)/[0-9]{6}$")
    as_of: AwareDatetime = Field(strict=False)


class BetaPacketBinding(StrictModel):
    kind: str = Field(pattern=r"^beta_archived_close_packet[.]v1$")
    capture_id: UUID = Field(strict=False)
    entity_id: str
    as_of: AwareDatetime
    owner_scope_hash: str = Field(pattern=HASH)
    profile_sha256: str = Field(pattern=HASH)
    bundle_ref: str = Field(pattern=HASH)
    source_payload_sha256: str = Field(pattern=HASH)
    source_use_scope: Literal['website_display', 'private_personal_validation'] = 'website_display'


class BetaCaptureStore:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], ledger: FiniteTaskLedger,
                 archive: PrivateSourceArchive) -> None:
        self.sessions, self.ledger, self.archive = sessions, ledger, archive
        profile = ledger.manifest.profile
        self.admission = BetaEquityAdmission(profile, archive,
                            expected_profile_sha256=fingerprint(profile.model_dump(mode="json")))

    async def _authority_receipts(self, refs: dict[str, str]) -> None:
        """Fixed IDs and outcome refs, not a signed 'approved' client flag."""
        await self.ledger.check()
        m = self.ledger.manifest
        known = {s.request.slot_id for s in m.slots}
        if not refs or not set(refs) <= known or any(not isinstance(v, str) for v in refs.values()):
            raise ValueError("BETA_CAPTURE_RECEIPTS_INVALID")
        reservations: dict[str, datetime] = {}
        async with self.ledger.sessions() as db, db.begin():
            await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            task = (await db.execute(text("SELECT policy_id,manifest_sha256 FROM beta_source_tasks WHERE task_id=:id"),
                                    {"id": m.task_id})).mappings().one()
            for s in m.slots:
                if s.request.slot_id not in refs:
                    continue
                row = (await db.execute(text("""SELECT r.*,o.status,o.category,o.receipt_ref FROM provider_requests r
                    JOIN LATERAL(SELECT * FROM provider_request_outcomes WHERE request_id=r.id ORDER BY id DESC LIMIT 1) o ON true
                    WHERE r.id=:id"""), {"id": s.request_id})).mappings().first()
                if (row is None or row["account_ref"] != m.profile.account_ref or row["policy_id"] != task["policy_id"]
                        or row["slot"] != s.request.slot_id or row["endpoint"] != s.request.endpoint
                        or row["params_hash"] != s.request.parameter_sha256
                        or (row["status"], row["category"], row["receipt_ref"]) != ("completed", "success", refs[s.request.slot_id])):
                    raise ValueError("BETA_CAPTURE_NOT_BOUND_TO_SHARED_LEDGER")
                # Timestamp checks run after releasing the authority connection.
                reservations[s.request.slot_id] = row["reserved_at"]
        for s in m.slots:
            if s.request.slot_id not in refs:
                continue
            ref, reserved = refs[s.request.slot_id], reservations[s.request.slot_id]
            receipt = await asyncio.to_thread(self.archive.read_signed, "receipt", ref)
            start, end = map(datetime.fromisoformat, (receipt["requested_at"], receipt["completed_at"]))
            if (receipt.get("request_id") != str(s.request_id)
                    or receipt.get("task_manifest_sha256") != m.sha256
                    or receipt.get("manifest_sha256") != s.phase_manifest_sha256
                    or not m.valid_from <= reserved <= start <= end <= m.valid_until):
                raise ValueError("BETA_CAPTURE_RECEIPT_LEDGER_MISMATCH")

    def _admit(self, owner: UUID, entity: str, refs: dict, at: datetime):
        m = self.ledger.manifest
        identity = m.profile.scope.identity(entity, at)
        return self.admission.admit(owner=owner, entity_id=entity, trade_date=m.trade_date,
            as_of=at, now=at, metadata_manifest_sha256=m.metadata_manifest_sha256,
            daily_manifest_sha256=m.daily_manifest_sha256,
            master_receipt_ref=refs["metadata_master"], calendar_receipt_ref=refs["metadata_calendar"],
            daily_receipt_ref=refs["first_close_"+identity.symbol],
            calendar_params=dict(m.slots[1].request.parameters))

    async def seal(self, entity: str, refs: dict[str, str]) -> UUID:
        m = self.ledger.manifest
        capture = uuid5(m.task_id, "capture/" + entity)
        identity = m.profile.scope.identity(entity, datetime.now(timezone.utc))
        selected = {k: refs[k] for k in ("metadata_master", "metadata_calendar", "first_close_"+identity.symbol)}
        await self._authority_receipts(dict(selected))
        async with self.sessions() as db:
            at = await db.scalar(text("SELECT clock_timestamp()"))
        row = await asyncio.to_thread(self._admit, m.owner_id, entity, selected, at)
        bundle = {"kind": "beta_source_capture.v1", "task_manifest_sha256": m.sha256,
                  "profile_sha256": row.profile_sha256, "entity_id": entity,
                  "receipts": selected, "input_sha256": row.input_sha256,
                  "source_use_scope": row.source_use_scope}
        ref = await asyncio.to_thread(self.archive.write_signed, "bundle", bundle)
        async with write_transaction(self.sessions) as db:
            await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k,0))"), {"k": "beta-capture/"+str(capture)})
            old = (await db.execute(text("SELECT bundle_ref FROM ai_v2.beta_source_captures WHERE capture_id=:id"), {"id": capture})).mappings().first()
            if old is not None:
                if old["bundle_ref"] != ref:
                    raise ValueError("BETA_CAPTURE_REPLAY_CONFLICT")
            else:
                await db.execute(text("""INSERT INTO ai_v2.beta_source_captures
                    (capture_id,task_id,owner_id,entity_id,trade_date,profile_sha256,manifest_sha256,bundle_ref,admitted_at)
                    VALUES(:id,:task,:owner,:entity,:day,:profile,:manifest,:ref,:at)"""),
                    {"id": capture, "task": m.task_id, "owner": m.owner_id, "entity": entity,
                     "day": m.trade_date, "profile": row.profile_sha256, "manifest": m.sha256, "ref": ref, "at": at})
        return capture

    async def read(self, owner: UUID, capture: UUID, entity: str, as_of: datetime):
        now = datetime.now(timezone.utc)
        if as_of.utcoffset() is None or as_of > now:
            raise RuntimeFailure(422, "BETA_CAPTURE_CUTOFF_INVALID")
        async with self.sessions() as db, db.begin():
            await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            stored = (await db.execute(text("""SELECT * FROM ai_v2.beta_source_captures
                WHERE capture_id=:id AND owner_id=:owner AND entity_id=:entity"""),
                {"id": capture, "owner": owner, "entity": entity})).mappings().first()
        if stored is None:
            raise RuntimeFailure(404, "BETA_CAPTURE_NOT_AVAILABLE")
        m = self.ledger.manifest
        if (stored["task_id"] != m.task_id or stored["manifest_sha256"] != m.sha256
                or stored["profile_sha256"] != fingerprint(m.profile.model_dump(mode="json"))
                or stored["trade_date"] != m.trade_date
                or not stored["admitted_at"] <= stored["sealed_at"] <= as_of):
            raise RuntimeFailure(503, "BETA_CAPTURE_BINDING_INVALID")
        try:
            bundle = await asyncio.to_thread(self.archive.read_signed, "bundle", stored["bundle_ref"])
            if (bundle.get("kind") != "beta_source_capture.v1" or bundle.get("task_manifest_sha256") != m.sha256
                    or bundle.get("profile_sha256") != fingerprint(m.profile.model_dump(mode="json"))
                    or bundle.get("entity_id") != entity):
                raise ValueError("BETA_CAPTURE_BUNDLE_INVALID")
            refs = bundle["receipts"]
            identity = m.profile.scope.identity(entity, stored["admitted_at"])
            if not isinstance(refs, dict) or set(refs) != {"metadata_master", "metadata_calendar", "first_close_"+identity.symbol}:
                raise ValueError("BETA_CAPTURE_RECEIPTS_INVALID")
            await self._authority_receipts(dict(refs))
            # Revalidate originals at the immutable recorded admission cutoff.
            # This is a historical replay, not a new fetch with an expired grant.
            row = await asyncio.to_thread(self._admit, owner, entity, refs, stored["admitted_at"])
            if (bundle["input_sha256"] != row.input_sha256
                    or bundle.get("source_use_scope", "website_display") != row.source_use_scope):
                raise ValueError("BETA_CAPTURE_INPUT_CHANGED")
            return row, dict(stored)
        except (ValueError, TypeError, KeyError, OSError):
            raise RuntimeFailure(503, "BETA_CAPTURE_ORIGINAL_NOT_ADMITTED") from None


class BetaClosePackets:
    def __init__(self, store: BetaCaptureStore) -> None:
        if not isinstance(store, BetaCaptureStore):
            raise ValueError("REAL_BETA_CAPTURE_STORE_REQUIRED")
        self.store, self.sessions = store, store.sessions

    @staticmethod
    def binding(packet: StandardDataPacket[dict]) -> BetaPacketBinding:
        return BetaPacketBinding.model_validate_json(canonical(packet.data["source_binding"]))

    @classmethod
    def validate_row(cls, stored: dict, packet: StandardDataPacket[dict]) -> None:
        binding = cls.binding(packet)
        # Validate structure above, then hash the exact recorded representation.
        # Legacy website bindings omit the newly introduced optional purpose.
        if (stored["admission_ref"] != "beta_close_v1:" + digest(packet.data["source_binding"])
                or stored["source_digest"] != binding.source_payload_sha256):
            raise RuntimeFailure(503, "BETA_PACKET_ADMISSION_INVALID")

    async def build(self, owner: UUID, request: BetaSnapshotRequest) -> StandardDataPacket[dict]:
        row, stored = await self.store.read(owner, request.capture_id, request.entity_id, request.as_of)
        binding = BetaPacketBinding(kind="beta_archived_close_packet.v1", capture_id=request.capture_id,
            entity_id=request.entity_id, as_of=request.as_of, owner_scope_hash=owner_hash(owner),
            profile_sha256=row.profile_sha256, bundle_ref=stored["bundle_ref"], source_payload_sha256=row.payload_refs[2],
            source_use_scope=row.source_use_scope)
        binding_value = binding.model_dump(mode="json")
        if row.source_use_scope == 'website_display':
            binding_value.pop('source_use_scope')
        # Reuse only the deterministic formatter, not the industry admission class.
        view = AdmittedCloseQuote(publication_id=request.capture_id, entity_id=row.entity_id, trade_date=row.trade_date,
            values=MappingProxyType({"close":str(row.close)}), units=MappingProxyType({"close":"CNY"}),
            close_unit="CNY", price_basis="nominal", first_observed_at=row.fetched_at,
            source_validated_at=stored["admitted_at"], recorded_publication_at=stored["sealed_at"],
            read_as_of=request.as_of, source_time=None, freshness="unknown", archive_bundle_ref=stored["bundle_ref"],
            source_payload_sha256=row.payload_refs[2], input_hash=row.input_sha256,
            output_hash=digest({"bundle":stored["bundle_ref"],"sealed":stored["sealed_at"].isoformat()}),
            policy_version="beta_source_capture.v1", calculation_version="beta_nominal_close.v1",
            source_use_review_ref=row.source_use_review_ref)
        return close_packet(view, owner, _binding=binding_value, _namespace="beta-close")

    async def verify(self, owner: UUID, packet: StandardDataPacket[dict]) -> None:
        binding = self.binding(packet)
        if binding.owner_scope_hash != owner_hash(owner):
            raise RuntimeFailure(404, "BETA_CAPTURE_NOT_AVAILABLE")
        expected = await self.build(owner, BetaSnapshotRequest(capture_id=binding.capture_id,
                                    entity_id=binding.entity_id, as_of=binding.as_of))
        if not hmac.compare_digest(digest(expected.model_dump(mode="json")), digest(packet.model_dump(mode="json"))):
            raise RuntimeFailure(503, "BETA_PACKET_CONTENT_MISMATCH")

    async def prepare(self, owner: UUID, request: BetaSnapshotRequest) -> StandardDataPacket[dict]:
        packet = await self.build(owner, request)
        from .claims import EvidenceContext
        from .renderer import TrustedFacts, pure_template_fallback
        result = pure_template_fallback(TrustedFacts(EvidenceContext.model_validate(packet.data["context"]), packet.data["templates"]), reason="MODEL_DISABLED")
        if result.reason_code == "EVIDENCE_REJECTED":
            raise RuntimeFailure(503, "BETA_PACKET_PERMIT_INVALID")
        value = packet.model_dump(mode="json")
        async with write_transaction(self.sessions) as db:
            await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k,0))"), {"k":"ai_v2/source_close/"+packet.entity_id})
            old = (await db.execute(text("SELECT * FROM ai_v2.data_snapshots WHERE snapshot_id=:id"), {"id":packet.snapshot_id})).mappings().first()
            if old is not None:
                self.validate_row(dict(old), packet)
                if old["packet"] != value or old["packet_sha256"] != digest(value):
                    raise RuntimeFailure(409, "BETA_PACKET_REPLAY_CONFLICT")
            else:
                revision = await db.scalar(text("SELECT COALESCE(max(revision),0)+1 FROM ai_v2.data_snapshots WHERE entity_id=:e"), {"e":packet.entity_id})
                await db.execute(text("""INSERT INTO ai_v2.data_snapshots
                    (snapshot_id,entity_id,revision,trade_date,source_time,fetch_time,available_time,as_of,source_digest,admission_ref,
                    trading_status,freshness,completeness,execution_status,answer_completeness,model_status,coverage_valid,coverage_eligible,
                    degrade_reason,evidence_refs,packet,packet_sha256)
                    VALUES(:id,:entity,:rev,:day,NULL,:fetch,:available,:cutoff,:source,:admission,
                    'unknown','unknown','partial','succeeded','partial','disabled',1,1,CAST(:reasons AS jsonb),CAST(:refs AS jsonb),CAST(:packet AS jsonb),:hash)"""),
                    {"id":packet.snapshot_id,"entity":packet.entity_id,"rev":revision,"day":packet.trade_date,
                     "fetch":packet.fetch_time,"available":packet.available_time,"cutoff":packet.as_of,
                     "source":self.binding(packet).source_payload_sha256,
                     "admission":"beta_close_v1:"+digest(packet.data["source_binding"]),"reasons":canonical(value["degrade_reason"]),
                     "refs":canonical(value["evidence_refs"]),"packet":canonical(value),"hash":digest(value)})
        return packet


async def collect_first_close(capture: BetaOnceCapture, store: BetaCaptureStore) -> dict:
    """Sequential, bounded, no registration or implicit repair on failure."""
    m = capture.ledger.manifest
    receipts, captures = {}, {}
    try:
        for s in m.slots:
            receipts[s.request.slot_id] = await capture.capture(s)
            if s.ordinal == 2:
                # Reject closed calendars / identity mismatch BEFORE daily calls.
                data = []
                for prior in m.slots[:2]:
                    r = capture.archive.read_signed("receipt", receipts[prior.request.slot_id])
                    data.append(parse_original(prior.request.endpoint, capture.archive.read_raw(r["payload_sha256"])))
                for identity in m.profile.scope.equities:
                    rows = [r for r in data[0] if r["ts_code"] == identity.ts_code]
                    if len(rows) != 1 or any(rows[0][k] != getattr(identity,k) for k in ("symbol","name","exchange")) or rows[0]["list_status"] != "L":
                        raise CaptureError("BETA_METADATA_IDENTITY_INVALID")
                days = [r for r in data[1] if r["cal_date"] == m.trade_date.strftime("%Y%m%d") and r["exchange"] == "SSE"]
                if len(days) != 1 or type(days[0]["is_open"]) is not int or days[0]["is_open"] != 1:
                    raise CaptureError("BETA_CALENDAR_NOT_OPEN")
            if s.phase == "first_close":
                entity = m.profile.scope.equities[s.ordinal-3].entity_id
                captures[entity] = str(await store.seal(entity, receipts))
        return {"task_id":str(m.task_id),"status":"captured","receipts":receipts,"captures":captures,
                "planned_requests":7,"actual_registered_slots":len(receipts),"model_calls":0}
    except asyncio.CancelledError:
        await capture._halt("collector_cancelled")
        raise
    except (ValueError, TypeError, KeyError, OSError):
        await capture._halt("collector_failed")
        raise
