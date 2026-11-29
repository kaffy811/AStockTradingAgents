"""English presentation policy for the original-text release."""
from __future__ import annotations

from typing import TypedDict

from app.core.config import settings
from app.services.english_translation_service import _HAN

PRESENTATION_POLICY_VERSION = "en-original-v1"


class EnglishResult(TypedDict, total=False):
    status: str
    text: str | None
    error_code: str
    retryable: bool


def english_capabilities() -> dict[str, str]:
    return {
        "dynamic_english_mode": settings.dynamic_english_mode,
        "presentation_policy_version": PRESENTATION_POLICY_VERSION,
    }


def localize_english(texts: list[str]) -> list[EnglishResult]:
    """Preserve the public batch contract while serving original-only presentation."""
    return [
        {"status": "failed", "text": None, "error_code": "TRANSLATION_DISABLED", "retryable": False}
        if _HAN.search(text) else {"status": "ready", "text": text}
        for text in texts
    ]
