"""Shared report selection and prompt-context helpers for report explanation chains."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select

from app.models.report_document import ReportDocument
from app.services.report_document_classifier import (
    KIND_ANNUAL_FULL, KIND_QUARTERLY, KIND_SEMI_ANNUAL_FULL, classify_report_document,
)
from app.services.report_period import ReportPeriod, canonical_report_type, parse_report_period


FORMAL_REPORT_TYPES = ("annual", "semi", "semi_annual", "q1", "q3")

@dataclass(frozen=True)
class ReportSelection:
    report_id: int | None
    symbol: str
    market: str
    ts_code: str
    stock_name: str | None
    report_year: int | None
    report_type: str | None
    period_end: str | None
    title: str | None
    disclosure_date: str | None
    selection_reason: str
    pdf_url: str | None = None
    source_url: str | None = None
    parsed: bool | None = None
    rag_status: str | None = None
    chunk_count: int | None = None
    switched_from_report_id: int | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and self.report_id is not None

    def metadata(self) -> dict[str, Any]:
        return {
            "report_id": self.report_id,
            "symbol": self.symbol,
            "market": self.market,
            "ts_code": self.ts_code,
            "stock_name": self.stock_name,
            "report_year": self.report_year,
            "report_type": self.report_type,
            "period_end": self.period_end,
            "title": self.title,
            "disclosure_date": self.disclosure_date,
            "pdf_url": self.pdf_url,
            "source_url": self.source_url,
            "parsed": self.parsed,
            "rag_status": self.rag_status,
            "chunk_count": self.chunk_count,
            "selection_reason": self.selection_reason,
            "switched_from_report_id": self.switched_from_report_id,
            "error": self.error,
        }


def parse_explicit_report_id(text: str) -> int | None:
    return parse_report_period(text).report_id


def parse_explicit_year(text: str) -> int | None:
    return parse_report_period(text).year


def parse_explicit_period(text: str) -> str | None:
    return parse_report_period(text).period_end


def parse_explicit_report_type(text: str, report_types: list[str] | None = None) -> str | None:
    return parse_report_period(text, report_types=report_types).report_type


def _ts_code_for(market: str, symbol: str) -> str:
    if "." in symbol:
        return symbol.upper()
    from app.services.security_entity_resolver import ts_code_for

    return ts_code_for((market or "CN").upper(), symbol)


def _empty_selection(*, market: str, symbol: str, reason: str, error: str, stock_name: str | None = None) -> ReportSelection:
    return ReportSelection(
        report_id=None,
        symbol=symbol,
        market=(market or "").upper(),
        ts_code=_ts_code_for(market, symbol) if symbol else "",
        stock_name=stock_name,
        report_year=None,
        report_type=None,
        period_end=None,
        title=None,
        disclosure_date=None,
        pdf_url=None,
        source_url=None,
        parsed=None,
        rag_status=None,
        chunk_count=None,
        selection_reason=reason,
        error=error,
    )


def _from_doc(
    doc: ReportDocument,
    *,
    market: str,
    symbol: str,
    stock_name: str | None = None,
    reason: str,
    switched_from_report_id: int | None = None,
) -> ReportSelection:
    return ReportSelection(
        report_id=int(doc.id),
        symbol=symbol,
        market=(market or "CN").upper(),
        ts_code=str(doc.ts_code or _ts_code_for(market, symbol)),
        stock_name=stock_name,
        report_year=doc.report_year,
        report_type=doc.report_type,
        period_end=doc.period_end,
        title=doc.title,
        disclosure_date=doc.disclosure_date,
        pdf_url=doc.pdf_url,
        source_url=doc.source_url,
        parsed=bool(doc.parsed),
        rag_status=doc.rag_status,
        chunk_count=doc.chunk_count,
        selection_reason=reason,
        switched_from_report_id=switched_from_report_id,
    )


def _formal_stmt(ts_code: str):
    return select(ReportDocument).where(
        ReportDocument.ts_code == ts_code,
        ReportDocument.report_type.in_(FORMAL_REPORT_TYPES),
    )


def _is_formal_doc_for_question(doc: ReportDocument, period: ReportPeriod) -> bool:
    from app.services.report_fact_publication import official_report_url

    if doc.pdf_url and official_report_url(doc.pdf_url) is None:
        return False
    if not period.matches(doc.report_year, doc.report_type, doc.period_end, report_id=doc.id):
        return False
    classification = classify_report_document(doc.title, report_type=doc.report_type, category=doc.source)
    expected_kind = {
        "annual": KIND_ANNUAL_FULL, "semi": KIND_SEMI_ANNUAL_FULL,
        "q1": KIND_QUARTERLY, "q3": KIND_QUARTERLY,
    }.get(canonical_report_type(doc.report_type))
    return classification.report_document_kind == expected_kind


def _scalars_to_formal_doc(scalars: Any, period: ReportPeriod, ts_code: str) -> ReportDocument | None:
    docs = scalars.all() if hasattr(scalars, "all") else None
    if not isinstance(docs, (list, tuple)):
        docs = [scalars.first()]
    return next((doc for doc in docs if doc is not None and doc.ts_code == ts_code
                 and _is_formal_doc_for_question(doc, period)), None)


async def list_report_selections(db: Any, *, market: str, symbol: str) -> list[ReportSelection]:
    period = parse_report_period("")
    result = await db.scalars(_formal_stmt(_ts_code_for(market, symbol)).order_by(
        ReportDocument.period_end.desc().nullslast(), ReportDocument.disclosure_date.desc().nullslast(),
        ReportDocument.id.desc(),
    ).limit(50))
    return [_from_doc(doc, market=market, symbol=symbol, reason="available_reports")
            for doc in result if _is_formal_doc_for_question(doc, period)]


async def resolve_report_selection(
    *,
    db: Any,
    market: str,
    symbol: str,
    ts_code: str | None = None,
    stock_name: str | None = None,
    question: str,
    report_id: int | None = None,
    report_types: list[str] | None = None,
    years: list[int] | None = None,
    memory_report_id: int | None = None,
) -> ReportSelection:
    if not symbol:
        return _empty_selection(
            market=market,
            symbol=symbol,
            stock_name=stock_name,
            reason="missing_symbol",
            error="无法确定股票代码，请明确要分析的公司。",
        )
    if not market:
        return _empty_selection(
            market=market,
            symbol=symbol,
            stock_name=stock_name,
            reason="missing_market",
            error="无法确定市场，请明确市场，例如 CN/600519。",
        )

    market = market.upper()
    ts_code = ts_code or _ts_code_for(market, symbol)
    period = parse_report_period(question, years=years, report_types=report_types, report_id=report_id)
    if period.conflict:
        return _empty_selection(
            market=market, symbol=symbol, stock_name=stock_name,
            reason="explicit_period_conflict", error="报告期、报告类型或报告 ID 存在冲突，请指定一份报告。",
        )

    explicit_report_id = period.report_id
    if explicit_report_id is not None:
        result = await db.execute(select(ReportDocument).where(ReportDocument.id == int(explicit_report_id)))
        doc = result.scalars().first()
        if doc is None:
            return _empty_selection(
                market=market,
                symbol=symbol,
                stock_name=stock_name,
                reason="explicit_report_id_not_found",
                error=f"未找到 report_id={explicit_report_id} 的财报，不能回退到其他报告。",
            )
        if doc.ts_code != ts_code:
            return _empty_selection(
                market=market,
                symbol=symbol,
                stock_name=stock_name,
                reason="explicit_report_id_mismatch",
                error=f"report_id={explicit_report_id} 不属于 {market}/{symbol}，不能混用其他公司的报告。",
            )
        if not _is_formal_doc_for_question(doc, period):
            return _empty_selection(
                market=market, symbol=symbol, stock_name=stock_name,
                reason="explicit_report_period_mismatch", error="指定报告 ID 与请求的报告期或类型不一致。",
            )
        return _from_doc(doc, market=market, symbol=symbol, stock_name=stock_name, reason="explicit_report_id")

    if period.year or period.period_end or period.report_type:
        stmt = _formal_stmt(ts_code)
        if period.year:
            stmt = stmt.where(ReportDocument.report_year == period.year)
        if period.period_end:
            stmt = stmt.where(ReportDocument.period_end == period.period_end)
        if period.report_type == "semi":
            stmt = stmt.where(ReportDocument.report_type.in_(("semi", "semi_annual")))
        elif period.report_type:
            stmt = stmt.where(ReportDocument.report_type == period.report_type)
        stmt = stmt.order_by(
            ReportDocument.period_end.desc().nullslast(),
            ReportDocument.disclosure_date.desc().nullslast(),
            ReportDocument.id.desc(),
        )
        result = await db.execute(stmt.limit(20))
        doc = _scalars_to_formal_doc(result.scalars(), period, ts_code)
        if doc is None:
            detail = period.period_end or period.year or period.report_type
            return _empty_selection(
                market=market,
                symbol=symbol,
                stock_name=stock_name,
                reason="explicit_period_not_found",
                error=f"未找到 {market}/{symbol} 在 {detail} 对应的正式财报。",
            )
        return _from_doc(doc, market=market, symbol=symbol, stock_name=stock_name, reason="explicit_year_or_period")

    if memory_report_id is not None:
        result = await db.execute(select(ReportDocument).where(ReportDocument.id == int(memory_report_id)))
        doc = result.scalars().first()
        if doc is not None and doc.ts_code == ts_code and _is_formal_doc_for_question(doc, period):
            return _from_doc(doc, market=market, symbol=symbol, stock_name=stock_name, reason="session_report_id")

    stmt = _formal_stmt(ts_code).order_by(
        ReportDocument.report_year.desc().nullslast(),
        ReportDocument.period_end.desc().nullslast(),
        ReportDocument.disclosure_date.desc().nullslast(),
        ReportDocument.id.desc(),
    )
    result = await db.execute(stmt.limit(20))
    doc = _scalars_to_formal_doc(result.scalars(), period, ts_code)
    if doc is None:
        return _empty_selection(
            market=market,
            symbol=symbol,
            stock_name=stock_name,
            reason="no_formal_report",
            error=f"未找到 {market}/{symbol} 的可用正式财报。",
        )
    switched = memory_report_id if memory_report_id and memory_report_id != doc.id else None
    return _from_doc(
        doc,
        market=market,
        symbol=symbol,
        stock_name=stock_name,
        reason="latest_formal_report",
        switched_from_report_id=switched,
    )


def is_narrow_question(question: str) -> bool:
    text = question or ""
    narrow_terms = ("现金流", "毛利率", "净利润", "利润", "营收", "收入", "负债", "分红", "ROE", "roe")
    return len(text.strip()) <= 24 and any(term in text for term in narrow_terms)


def report_scope_line(selection: ReportSelection) -> str:
    if not selection.ok:
        return selection.error or "报告范围无法确定。"
    return (
        f"{selection.market}/{selection.symbol}，report_id={selection.report_id}，"
        f"{selection.report_year or '未知年份'}，{selection.report_type or '未知类型'}，"
        f"报告期 {selection.period_end or '未知'}"
    )
