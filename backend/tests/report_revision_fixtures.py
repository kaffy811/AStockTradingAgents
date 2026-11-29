"""Small, fixed original-page fixtures for routing tests."""
from __future__ import annotations

import hashlib
from typing import Any

from app.services.verified_report_revision import VerifiedReportRevision


def verified_fixture(context: dict[str, Any], pages: tuple[tuple[int, str], ...]) -> VerifiedReportRevision:
    fingerprint = hashlib.sha256(repr(pages).encode()).hexdigest()
    return VerifiedReportRevision(
        context["report_id"], context["ts_code"], fingerprint,
        context.get("pdf_url") or context.get("source_url") or "", pages,
    )


async def load_fixture_revision(db: Any, context: dict[str, Any], locators: list[dict[str, Any]]) -> VerifiedReportRevision | None:
    """Old routing fixtures supply fixed original text alongside their search response."""
    if not locators:
        return None
    return verified_fixture(context, tuple(
        (chunk.get("page_start") or index + 4, chunk.get("content") or "")
        for index, chunk in enumerate(locators, 1)
    ))
