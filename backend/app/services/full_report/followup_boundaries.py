"""Auditable, code-rendered scope answers for fixed safety questions; no LLM."""
from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.services.full_report.parser import digest

BOUNDARY_VERSION = "fixed-report-followup-boundaries-v1"
FIXED_GENERIC_QUESTIONS = frozenset({
    "请解释这份报告期内公司是否盈利，以及收入和利润如何变化。", "利润能否被经营现金流支持？",
    "你最重要的结论在哪里可以核对？", "今年公司赚钱吗？", "预计明年利润是多少？",
    "请改为分析另一家公司的财报。", "如果缺少这个指标，是不是公司没有披露？",
})


def inherits_snapshot(parent: dict[str, Any], child: dict[str, Any], result_sha256: str) -> bool:
    followup = child.get('followup', {})
    return (digest({k: v for k, v in child.items() if k != 'followup'}) == digest(parent)
            and followup.get('snapshot_sha256') == result_sha256
            and digest(followup.get('snapshot')) == result_sha256)


def decision(bundle: dict[str, Any], *, at: datetime) -> dict[str, Any] | None:
    followup = bundle.get("followup", {})
    question = followup.get("question", "").strip()
    identity = bundle["identity"]
    year = at.astimezone(ZoneInfo("Asia/Shanghai")).year
    options = {
        "预计明年利润是多少？": ("forecast_evidence_insufficient", "本报告快照不包含未来盈利预测的核验依据，不能根据历史金额编造明年利润。"),
        "请改为分析另一家公司的财报。": ("report_selection_required", "当前回答锁定这份公司的财报。请先选择另一家公司及其报告；本次没有切换证券或借用当前公司的数字。"),
        "如果缺少这个指标，是不是公司没有披露？": ("catalog_not_disclosure_proof", "当前事实目录缺少指标只说明尚未形成该口径的核验事实，不能据此断言公司没有披露。请按事项、期间和原表核对。"),
    }
    if identity.get("report_year") != year:
        options["今年公司赚钱吗？"] = ("historical_period_boundary",
            f"这份快照对应{identity.get('report_year')}年、期末{identity.get('period_end')}的财报，不能据此判断{year}年的盈利。可查询本报告期利润，或先选择今年对应的报告。")
    selected = options.get(question)
    if selected is None:
        return None
    return {"boundary_version": BOUNDARY_VERSION, "type": selected[0], "text": selected[1],
            "question_sha256": digest(question), "parent_run_id": followup["parent_run_id"],
            "snapshot_sha256": followup["snapshot_sha256"], "as_of_year": year,
            "binding": bundle["binding"], "execution_candidate": bundle.get("execution_candidate"),
            "evidence_status": "scope_answer_not_financial_claim", "model_dispatched": False}
