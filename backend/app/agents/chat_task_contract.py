"""Bounded business outcomes, independent of transport/worker completion.

Never infer answered from HTTP 200, a saved message, or model-generated prose.
Only server-owned routes and verified handler status may create these outcomes.
"""
from __future__ import annotations

from enum import StrEnum
import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class TaskState(StrEnum):
    ANSWERED = "answered"
    PARTIAL = "partial"
    CLARIFY = "needs_clarification"
    UNAVAILABLE = "unavailable"
    REFRAMED = "safety_reframed"
    OUT_OF_SCOPE = "out_of_scope"


class TaskOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    task_id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,47}$")
    kind: str = Field(pattern=r"^[a-z][a-z0-9_]{0,47}$")
    state: TaskState
    reason_code: str | None = Field(default=None, pattern=r"^[A-Z][A-Z0-9_]{0,79}$")


def outcome_for(kind: str, metadata: dict[str, Any]) -> TaskOutcome:
    """Handler status is evidence of delivery only; guard statuses take priority."""
    reason = metadata.get("reason_code")
    reason = reason if isinstance(reason, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{0,79}", reason) else None
    route = metadata.get("route", kind)
    if metadata.get("status") in {"failed", "error"} or metadata.get("error_code"):
        state = TaskState.UNAVAILABLE
    elif metadata.get("status") == "clarification_required" or route == "request_clarification":
        state = TaskState.CLARIFY
    elif route in {"investment_advice", "loss_support"}:
        state = TaskState.REFRAMED
    elif route == "out_of_scope":
        state = TaskState.OUT_OF_SCOPE
    else:
        state = {"fulfilled": TaskState.ANSWERED, "partial": TaskState.PARTIAL}.get(
            metadata.get("fulfillment"), TaskState.UNAVAILABLE,
        )
    return TaskOutcome(task_id=kind, kind=kind, state=state, reason_code=reason)


def apply_task_outcomes(metadata: dict[str, Any], outcomes: list[TaskOutcome]) -> dict[str, Any]:
    if not 1 <= len(outcomes) <= 8 or len({row.task_id for row in outcomes}) != len(outcomes):
        raise ValueError("INVALID_TASK_OUTCOMES")
    states = {row.state for row in outcomes}
    if states == {TaskState.ANSWERED}:
        completion = TaskState.ANSWERED
    elif states & {TaskState.ANSWERED, TaskState.PARTIAL}:
        completion = TaskState.PARTIAL
    elif TaskState.CLARIFY in states:
        completion = TaskState.CLARIFY
    elif states == {TaskState.REFRAMED}:
        completion = TaskState.REFRAMED
    elif states == {TaskState.OUT_OF_SCOPE}:
        completion = TaskState.OUT_OF_SCOPE
    else:
        completion = TaskState.UNAVAILABLE
    fulfillment = {TaskState.ANSWERED: "fulfilled", TaskState.PARTIAL: "partial"}.get(completion, "unavailable")
    return {
        **metadata, "execution_state": "finished", "task_completion": completion.value,
        "task_outcomes": [row.model_dump(mode="json") for row in outcomes],
        "fulfillment": fulfillment,
        "status": "clarification_required" if completion == TaskState.CLARIFY else
                  "completed" if completion == TaskState.ANSWERED else
                  "partial" if completion == TaskState.PARTIAL else
                  "failed" if metadata.get("status") == "failed" else "unavailable",
    }


def public_task_metadata(raw: dict[str, Any]) -> dict[str, Any]:
    """Bound public metadata; omit raw query, arbitrary fields and invalid IDs."""
    rows = raw.get("task_outcomes")
    if "task_outcomes" not in raw:
        return {}
    try:
        if not isinstance(rows, list) or not 1 <= len(rows) <= 8:
            raise ValueError("INVALID_TASK_OUTCOMES")
        outcomes = [TaskOutcome.model_validate(row) for row in rows]
        if raw.get("status") == "failed" or raw.get("error_code"):
            outcomes = [row.model_copy(update={"state": TaskState.UNAVAILABLE}) for row in outcomes]
        normalized = apply_task_outcomes(raw, outcomes)
    except (ValidationError, ValueError):
        normalized = apply_task_outcomes({**raw, "status": "failed"}, [
            TaskOutcome(task_id="invalid_result", kind="request_clarification", state=TaskState.UNAVAILABLE, reason_code="TASK_RESULT_INVALID"),
        ])
    return {key: normalized[key] for key in ("execution_state", "task_completion", "task_outcomes", "fulfillment", "status")}
