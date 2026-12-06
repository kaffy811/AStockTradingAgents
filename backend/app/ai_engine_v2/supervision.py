"""Local child-process evidence, not heartbeat/lease-expiry death guessing.

Only a server supervisor holding the original multiprocessing Process handle
can observe that child exiting. No HTTP/client PID, certificate or 'dead' flag
is accepted. A restarted controller cannot recover another controller's work.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from multiprocessing.process import BaseProcess
from uuid import UUID, uuid4

from .api import RuntimeFailure


@dataclass(frozen=True)
class ChildIdentity:
    worker_id: UUID
    supervisor_id: UUID
    process_id: int


@dataclass(frozen=True)
class ChildExit:
    identity: ChildIdentity
    exit_code: int
    observed_at: datetime


class ChildSupervisor:
    """In-process trust boundary owned by the server, never a public factory."""

    def __init__(self) -> None:
        self.supervisor_id = uuid4()
        self._children: dict[UUID, tuple[ChildIdentity, BaseProcess]] = {}

    def track(self, process: BaseProcess) -> ChildIdentity:
        for identity, existing in self._children.values():
            if existing is process:
                return identity
        if not isinstance(process, BaseProcess):
            raise RuntimeFailure(409, 'SUPERVISOR_PROCESS_REQUIRED')
        try:
            if process.pid is None or not process.is_alive():
                raise RuntimeFailure(409, 'WORKER_NOT_RUNNING_AT_REGISTRATION')
            identity = ChildIdentity(uuid4(), self.supervisor_id, process.pid)
        except (AssertionError, ValueError, OSError):
            raise RuntimeFailure(409, 'WORKER_SCOPE_UNVERIFIABLE') from None
        self._children[identity.worker_id] = identity, process
        return identity

    def observe_exit(self, worker_id: UUID) -> ChildExit:
        item = self._children.get(worker_id)
        if item is None:
            raise RuntimeFailure(409, 'WORKER_SCOPE_UNVERIFIABLE')
        identity, process = item
        try:
            # Process.exitcode is reaped from the original child handle. A new
            # process reusing the same numeric PID is not that child handle.
            code = process.exitcode
            if code is None or process.is_alive():
                raise RuntimeFailure(409, 'WORKER_NOT_CONFIRMED_DEAD')
        except (AssertionError, ValueError, OSError):
            raise RuntimeFailure(409, 'WORKER_SCOPE_UNVERIFIABLE') from None
        return ChildExit(identity, code, datetime.now(timezone.utc))
