"""Never forward raw model tokens. Buffer, validate, commit, then deliver.

A placeholder-aware token buffer alone cannot prove later text will be safe.
Status events may be immediate; financial blocks require whole-candidate guard.
"""
from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
import json
from typing import Any

from .claims import AnswerEnvelope
from .renderer import RenderResult, TrustedFacts, render_and_guardrail


class SafeCandidateBuffer:
    def __init__(self, max_bytes: int = 65536) -> None:
        self._data = bytearray()
        self._limit = max_bytes
        self._finished = False

    def feed(self, fragment: bytes) -> tuple[()]:
        if self._finished:
            raise ValueError('CANDIDATE_ALREADY_FINALIZED')
        if len(self._data) + len(fragment) > self._limit:
            raise ValueError('OUTPUT_TOO_LARGE')
        self._data.extend(fragment)
        # Includes incomplete UTF-8/JSON/placeholders. Release nothing yet.
        return ()

    def finish(self, facts: TrustedFacts) -> RenderResult:
        if self._finished:
            raise ValueError('CANDIDATE_ALREADY_FINALIZED')
        self._finished = True
        return render_and_guardrail(bytes(self._data), facts)


@dataclass(frozen=True)
class CommittedEvent:
    run_id: str
    seq: int
    event: str
    payload: dict[str, Any]

    def encode(self) -> str:
        if self.event not in {'status', 'answer_committed', 'done', 'failed'} or self.seq < 1:
            raise ValueError('INVALID_COMMITTED_EVENT')
        # JSON escapes source newlines; they cannot introduce another SSE event.
        return f'id: {self.run_id}:{self.seq}\nevent: {self.event}\ndata: {json.dumps(self.payload, ensure_ascii=False, allow_nan=False)}\n\n'


async def delivered_events(events: AsyncIterator[CommittedEvent], *,
                           after_seq: int, committed_answer_id: str | None = None,
                           expected_run_id: str | None = None) -> AsyncIterator[str]:
    """Repository verifies owner and immutable answer checksum BEFORE yielding."""
    previous = after_seq
    async for event in events:
        if expected_run_id is not None and event.run_id != expected_run_id:
            raise ValueError('EVENT_RUN_MISMATCH')
        if event.seq <= previous:
            continue
        if event.seq != previous + 1:
            raise ValueError('EVENT_SEQUENCE_GAP')
        if event.event == 'answer_committed':
            envelope = AnswerEnvelope.model_validate(event.payload)
            if envelope.turn_request_id != event.run_id:
                raise ValueError('EVENT_ANSWER_RUN_MISMATCH')
            committed_answer_id = envelope.answer_id
        if event.event == 'done' and (not committed_answer_id or event.payload.get('answer_id') != committed_answer_id):
            raise ValueError('DONE_WITHOUT_COMMITTED_ANSWER')
        yield event.encode()
        previous = event.seq
