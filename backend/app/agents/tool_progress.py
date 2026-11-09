"""Public tool progress contains execution metadata only."""
from __future__ import annotations

import re

_PROGRESS_EVENTS = {"tool_started", "tool_completed", "tool_call_start", "tool_call_result"}
_STATUS = {"pending", "running", "success", "partial", "fulfilled", "unavailable", "failed", "error", "skipped"}


def public_tool_progress(event_type: str, payload: dict) -> dict:
    if event_type not in _PROGRESS_EVENTS:
        return payload
    nested = payload.get("tool_event")
    source = nested if isinstance(nested, dict) else payload
    name = source.get("tool_name") or source.get("name")
    safe_name = name if isinstance(name, str) and re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,79}", name) else "tool"
    safe = {"name" if source is nested else "tool_name": safe_name}
    status = source.get("status")
    if isinstance(status, str) and status in _STATUS:
        safe["status"] = status
    if isinstance(source.get("ok"), bool):
        safe["ok"] = source["ok"]
    duration = source.get("duration_ms")
    if type(duration) is int and duration >= 0:
        safe["duration_ms"] = duration
    if source.get("source") == "tool_registry":
        safe["source"] = "tool_registry"
    if source.get("permission_level") in ("read_only", "requires_confirmation", "write"):
        safe["permission_level"] = source["permission_level"]
    return {"tool_event": safe} if source is nested else safe
