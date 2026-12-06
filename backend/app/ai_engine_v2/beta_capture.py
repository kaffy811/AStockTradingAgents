"""Bounded once-only capture: real shared ledger + durable private intent.

No policy approval, DDL or scheduler is executed here. An approved manifest is
read back from the authority; local intents are NOT a replacement quota ledger.
"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import logging
import os
from pathlib import Path
import stat
from typing import Callable, Iterator

import httpx

from app.services.industry_source_archive import MAX_BYTES, PrivateSourceArchive
from .beta_equity_source import FIELDS, parse_original, BetaSourceRejected
from .beta_scope import fingerprint
from .beta_source_tasks import FiniteSlot, FiniteTaskLedger

log = logging.getLogger(__name__)
URL = "https://api.tushare.pro"


class CaptureError(ValueError):
    pass


class PrivateIntentJournal:
    def __init__(self, root: Path) -> None:
        root = root.absolute()
        if any(p.is_symlink() for p in (root, *root.parents)):
            raise ValueError("BETA_JOURNAL_SYMLINK_FORBIDDEN")
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = root.stat()
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError("BETA_PRIVATE_JOURNAL_REQUIRED")
        self.root = root

    @contextmanager
    def lock(self, s: FiniteSlot) -> Iterator[None]:
        fd = os.open(self.root / (str(s.request_id) + ".lock"),
                     os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise CaptureError("BETA_PRIVATE_LOCK_REQUIRED")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise CaptureError("BETA_REQUEST_BUSY") from None
            yield
        finally:
            os.close(fd)

    def begin(self, s: FiniteSlot, manifest_hash: str) -> None:
        raw = json.dumps({"request_id": str(s.request_id), "manifest_sha256": manifest_hash,
                          "slot": s.request.slot_id}, sort_keys=True).encode()
        path = self.root / (str(s.request_id) + ".intent")
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        except FileExistsError:
            raise CaptureError("BETA_REQUEST_UNKNOWN_NO_RESEND") from None
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        directory = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


class BetaOnceCapture:
    def __init__(self, ledger: FiniteTaskLedger, archive: PrivateSourceArchive,
                 journal: PrivateIntentJournal, *, _transport: httpx.AsyncBaseTransport | None = None,
                 _clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        if not isinstance(ledger, FiniteTaskLedger) or not isinstance(archive, PrivateSourceArchive):
            raise ValueError("REAL_FINITE_LEDGER_AND_ARCHIVE_REQUIRED")
        self.ledger, self.archive, self.journal = ledger, archive, journal
        self.transport, self.clock = _transport, _clock

    async def _halt(self, reason: str) -> None:
        try:
            async with asyncio.timeout(2):
                await self.ledger.stop(reason)
        except (Exception, asyncio.CancelledError):
            # Never convert this to permission to retry. A durable intent or
            # unsettled predecessor also blocks recovery and the next slot.
            log.error("beta_capture_stop_unconfirmed reason=%s", reason)

    async def capture(self, s: FiniteSlot) -> str:
        if s not in self.ledger.manifest.slots:
            raise CaptureError("BETA_SLOT_OUTSIDE_MANIFEST")
        with self.journal.lock(s):
            return await self._capture_locked(s)

    async def _capture_locked(self, s: FiniteSlot) -> str:
        m, p = self.ledger.manifest, self.ledger.manifest.profile
        await self.ledger.check()
        permit = self.ledger.permit(s)
        old = await permit.lookup(s.request_id)
        if old is not None:
            if (old["endpoint"] != s.request.endpoint or old["params_hash"] != s.request.parameter_sha256
                    or old["slot"] != s.request.slot_id):
                raise CaptureError("BETA_REQUEST_ID_CONFLICT")
            if old.get("status") == "completed" and old.get("category") == "success" and old.get("receipt_ref"):
                receipt = self.archive.read_signed("receipt", old["receipt_ref"])
                if receipt.get("request_id") != str(s.request_id) or receipt.get("task_manifest_sha256") != m.sha256:
                    raise CaptureError("BETA_REPLAY_RECEIPT_MISMATCH")
                self.archive.read_raw(receipt["payload_sha256"])
                return old["receipt_ref"]
            await self._halt("unsettled_request")
            raise CaptureError("BETA_REQUEST_UNKNOWN_NO_RESEND")
        now = self.clock()
        if now.utcoffset() is None or not m.valid_from <= now < m.valid_until:
            raise CaptureError("BETA_CAPTURE_WINDOW_CLOSED")
        await asyncio.to_thread(self.verify_materials, now)
        try:
            self.journal.begin(s, m.sha256)
        except CaptureError:
            await self._halt("durable_intent_without_result")
            raise
        try:
            reserved = await permit.reserve(s.request_id, s.request.endpoint, s.request.parameter_sha256)
            if reserved is not True:
                raise CaptureError("BETA_RESERVATION_NOT_NEW")
        except Exception:
            await self._halt("reservation_unconfirmed")
            raise CaptureError("BETA_RESERVATION_NOT_CONFIRMED_NO_SEND") from None
        start = self.clock()
        if start.utcoffset() is None or start >= m.valid_until:
            await self._halt("capture_window_closed")
            raise CaptureError("BETA_CAPTURE_WINDOW_CLOSED")
        remaining = (m.valid_until-start).total_seconds()
        params, api = dict(s.request.parameters), s.request.endpoint
        raw, status, complete, category, rows = bytearray(), None, False, None, []
        try:
            async with asyncio.timeout(min(15, remaining)):
                async with httpx.AsyncClient(timeout=min(10, remaining), trust_env=False,
                        follow_redirects=False, transport=self.transport,
                        headers={"Accept-Encoding": "identity"}) as client:
                    async with client.stream("POST", URL, json={"api_name": api,
                            "token": self.ledger.token, "params": params,
                            "fields": ",".join(FIELDS[api])}) as response:
                        status = response.status_code
                        if response.headers.get("content-encoding", "identity").lower() not in ("", "identity"):
                            category = "unsupported_encoding"
                        else:
                            async for chunk in response.aiter_bytes(64 * 1024):
                                if len(raw)+len(chunk) > MAX_BYTES:
                                    category = "response_size_exceeded"
                                    break
                                raw.extend(chunk)
                            else:
                                complete = True
            if category is None:
                category = {401: "credential_invalid", 403: "permission_denied", 429: "rate_limited"}.get(status)
                if status != 200 and category is None:
                    category = "provider_error"
                if category is None:
                    try:
                        rows = parse_original(api, bytes(raw))
                        if not rows:
                            category = "empty_result"
                    except (ValueError, KeyError, TypeError):
                        category = "response_invalid"
        except asyncio.CancelledError:
            try:
                async with asyncio.timeout(2):
                    await permit.outcome(s.request_id, "unknown", "cancelled")
            except (Exception, asyncio.CancelledError):
                log.error("beta_capture_cancel_settlement_unconfirmed")
            finally:
                await self._halt("cancelled")
            raise
        except (TimeoutError, httpx.TimeoutException):
            category = "transport_timeout"
        except httpx.HTTPError:
            category = "transport_error"
        end = self.clock()
        if end.utcoffset() is None or not start <= end <= m.valid_until:
            category = "clock_or_window_invalid"
        try:
            payload_ref = await asyncio.to_thread(self.archive.write_raw, bytes(raw))
            receipt = {"origin": URL, "request_id": str(s.request_id), "endpoint": api,
                "params": params, "fields": list(FIELDS[api]), "requested_at": start.isoformat(),
                "completed_at": end.isoformat(), "http_status": status,
                "provider_code": 0 if category is None else None, "row_count": len(rows),
                "error_category": category, "response_complete": complete,
                "payload_sha256": payload_ref, "account_ref": p.account_ref,
                "release_id": p.release_id, "image_sha256": p.image_sha256,
                "manifest_sha256": s.phase_manifest_sha256,
                "task_manifest_sha256": m.sha256, "task_id": str(m.task_id), "slot_id": s.request.slot_id}
            ref = await asyncio.to_thread(self.archive.write_signed, "receipt", receipt)
            unknown = category in {"transport_timeout", "transport_error", "clock_or_window_invalid"}
            await permit.outcome(s.request_id, "unknown" if unknown else "failed" if category else "completed",
                                 category or "success", ref)
        except Exception:
            await self._halt("archive_or_settlement_unconfirmed")
            raise CaptureError("BETA_ARCHIVE_OR_SETTLEMENT_UNCONFIRMED") from None
        if category:
            await self._halt(category)
            raise CaptureError("BETA_CAPTURE_FAILED:" + category)
        log.info("beta_source_slot_captured ordinal=%s", s.ordinal)
        return ref

    def verify_materials(self, now: datetime) -> None:
        from .published_sources import SourceUseReview, verify_personal_source_use
        m, p = self.ledger.manifest, self.ledger.manifest.profile
        if not p.valid_from <= now < p.valid_until:
            raise CaptureError("BETA_PROFILE_EXPIRED")
        review = SourceUseReview.model_validate_json(json.dumps(self.archive.read_signed("bundle", p.source_use_review_ref)))
        config = self.archive.read_signed("bundle", p.archive_config_ref)
        if (review.account_ref != p.account_ref or m.owner_id not in review.owner_ids
                or "shadow" not in review.environments or not set(FIELDS) <= set(review.endpoints)
                or not review.valid_from <= review.reviewed_at <= now < review.valid_until
                or config.get("kind") != "beta_archive_config.v1" or config.get("account_ref") != p.account_ref
                or config.get("release_id") != p.release_id or config.get("image_sha256") != p.image_sha256):
            raise CaptureError("BETA_MATERIAL_SCOPE_INVALID")
        self.archive.read_raw(review.supplier_document_ref)
        verify_personal_source_use(review, self.archive, account_ref=p.account_ref, owner=m.owner_id)
        for r in p.scope.equities:
            p.scope.identity(r.entity_id, now)
            self.archive.read_raw(r.identity_extract_sha256)
