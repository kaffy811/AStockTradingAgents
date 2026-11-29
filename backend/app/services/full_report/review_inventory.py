"""Read-only preparation for human currency review; never grants G1 approval."""
from __future__ import annotations

import re
from typing import Any

from app.services.full_report.financial_cells import reporting_currency_evidence
from app.services.verified_report_revision import VerifiedReportRevision

CURRENCY_REVIEW_VERSION = "g1-currency-review-v1"


def currency_review_inventory(revision: VerifiedReportRevision) -> dict[str, Any]:
    statements = []
    mentions = 0
    for page, text in revision.pages:
        lines = text.splitlines()
        for index, line in enumerate(lines):
            if not re.search(r"记账本位币|列报货币|币种|货币单位|单位.{0,8}(?:元|千元)|财务报表.{0,20}人民币", line):
                continue
            mentions += 1
            if len(statements) >= 200:
                continue
            excerpt = "\n".join(lines[max(0, index - 1):index + 2])[:800]
            functional = "记账本位币" in line
            statements.append({
                "physical_page": page, "line_index": index + 1, "excerpt": excerpt,
                "classification": "functional_currency_not_reporting_approval" if functional else "currency_or_unit_candidate",
                "review_status": "pending", "automatically_admissible": False,
            })
    return {
        "rule_version": CURRENCY_REVIEW_VERSION, "pdf_sha256": revision.sha256,
        "explicit_reporting_declarations": reporting_currency_evidence(revision),
        "checked_pages": [number for number, _ in revision.pages],
        "candidate_declarations": statements, "total_mentions": mentions,
        "candidate_list_truncated": mentions > len(statements),
        "financial_review_status": "pending", "review_record_id": None,
        "policy": "unit_and_functional_currency_do_not_establish_reporting_currency",
    }
