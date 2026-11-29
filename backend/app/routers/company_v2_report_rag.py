"""Company V2 single-report RAG API."""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path as FsPath
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Header, Path
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.dependencies import get_current_user
from app.models.report_document import ReportDocument
from app.services.company_v2_report_comparison_answer_service import (
    company_v2_report_comparison_answer_service,
)
from app.services.company_v2_financial_evidence_fusion_service import (
    company_v2_financial_evidence_fusion_service,
)
from app.services.company_v2_financial_fusion_circuit_breaker import company_v2_financial_fusion_circuit_breaker
from app.services.company_v2_financial_fusion_health_service import company_v2_financial_fusion_health_service
from app.services.company_v2_financial_fusion_metrics import company_v2_financial_fusion_metrics
from app.services.company_v2_financial_fusion_rollout_service import company_v2_financial_fusion_rollout_service
from app.services.company_v2_report_rag_answer_service import company_v2_report_rag_answer_service
from app.services.company_v2_report_rag_index_manager import company_v2_report_rag_index_manager
from app.services.company_v2_report_rag_index_service import (
    ReportDescriptor,
    company_v2_report_rag_index_service,
)
from app.services.company_v2_snapshot_cache_service import company_v2_snapshot_cache_service

log = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v2/company/{market}/{symbol}/reports",
    tags=["company-v2-report-rag"],
)


class ReportRagQueryBody(BaseModel):
    question: str = Field(..., min_length=1, max_length=500)
    top_k: int = Field(default=6, ge=1, le=12)
    answer_style: str = Field(default="concise")
    language: str = Field(default="zh")


class ReportComparisonRequest(BaseModel):
    report_ids: list[int] = Field(..., min_length=2, max_length=4)
    question: str = Field(..., min_length=1, max_length=500)
    comparison_mode: str = Field(default="generic_comparison")
    top_k_per_report: int = Field(default=4, ge=1, le=8)
    answer_style: str = Field(default="concise")


class FinancialFusionRunRequest(BaseModel):
    fields: list[str] = Field(default_factory=list)
    refresh: bool = Field(default=False)


def _json(payload: dict[str, Any], status_code: int = 200) -> JSONResponse:
    return JSONResponse(payload, status_code=status_code)


async def _invalidate_company_report_caches(market: str, symbol: str) -> None:
    market = market.upper()
    await company_v2_snapshot_cache_service.invalidate_patterns([
        f"company_v2:{market}:{symbol}:*",
        f"company_reports:{market}:{symbol}:*",
    ])


def _symbol_from_ts_code(ts_code: str | None) -> str:
    return (ts_code or "").split(".")[0]


def _report_source_url(doc: ReportDocument) -> str:
    return doc.pdf_url or doc.source_url or ""


def _report_ready(doc: ReportDocument) -> bool:
    return bool(doc.parsed and doc.parse_status in {"parsed", "partial"})


def _rag_ready(report_id: int) -> bool:
    return company_v2_report_rag_index_service.status(report_id).get("status") in {"indexed", "partial"}


def _structured_ready(symbol: str, report_id: int, report_year: int | None, report_type: str | None) -> bool:
    structured = company_v2_financial_evidence_fusion_service._load_structured(symbol, report_id, report_year, report_type)  # noqa: SLF001
    return structured.get("source_mode") != "unavailable"


def _find_sidecar(doc: ReportDocument) -> FsPath | None:
    if doc.local_path:
        sidecar = FsPath(doc.local_path).with_suffix(".pages.json")
        if sidecar.exists():
            return sidecar
    for candidate in FsPath("/tmp/company_v2_report_pdfs").glob(f"company_v2_report_{doc.id}_*.pages.json"):
        if candidate.exists():
            return candidate
    return None


async def _load_report(
    *,
    report_id: int,
    market: str,
    symbol: str,
    db: AsyncSession,
) -> ReportDocument:
    result = await db.execute(select(ReportDocument).where(ReportDocument.id == report_id))
    doc: ReportDocument | None = result.scalars().first()
    if not doc:
        raise HTTPException(status_code=404, detail={"error_code": "REPORT_NOT_FOUND", "message": "report_id not found"})
    if _symbol_from_ts_code(doc.ts_code) != symbol:
        raise HTTPException(status_code=409, detail={"error_code": "REPORT_SYMBOL_MISMATCH", "message": "report_id does not belong to this symbol"})
    if market.upper() != "CN":
        raise HTTPException(status_code=400, detail={"error_code": "UNSUPPORTED_MARKET", "message": "Only CN market is supported"})
    return doc


def _descriptor_from_doc(doc: ReportDocument, market: str, symbol: str) -> ReportDescriptor:
    return ReportDescriptor(
        report_id=int(doc.id),
        market=market.upper(),
        symbol=symbol,
        company_name=None,
        report_year=int(doc.report_year or 0),
        report_type=doc.report_type or "annual",
        announcement_date=doc.disclosure_date,
        source_url=_report_source_url(doc),
        pdf_hash=doc.file_sha256,
        report_title=doc.title,
    )


@router.get("/rag/indexes")
async def list_company_v2_report_rag_indexes(
    market: str = Path(...),
    symbol: str = Path(...),
) -> JSONResponse:
    if market.upper() != "CN":
        return _json({"ok": False, "error_code": "UNSUPPORTED_MARKET", "message": "Only CN market is supported"}, 400)
    return _json({"ok": True, "symbol": symbol, "indexes": company_v2_report_rag_index_manager.list_indexes(symbol)})


@router.post("/{report_id}/rag/index")
async def index_company_v2_report_rag(
    market: str = Path(...),
    symbol: str = Path(...),
    report_id: int = Path(...),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    doc = await _load_report(report_id=report_id, market=market, symbol=symbol, db=db)
    if not doc.parsed or doc.parse_status not in {"parsed", "partial"}:
        return _json({"ok": False, "status": "failed", "error_code": "PDF_NOT_PARSED", "message": "PDF must be downloaded and parsed before indexing"}, 412)
    sidecar = _find_sidecar(doc)
    if not sidecar:
        return _json({"ok": False, "status": "failed", "error_code": "PDF_NOT_PARSED", "message": "page sidecar unavailable"}, 412)
    job = company_v2_report_rag_index_manager.enqueue_create_index(_descriptor_from_doc(doc, market, symbol), sidecar)
    await _invalidate_company_report_caches(market, symbol)
    return _json({"ok": True, "report_id": report_id, "job_id": job["job_id"], "status": job["status"], "duplicate": job.get("duplicate", False)})


async def _admit_report_preparation(user=Depends(get_current_user)):
    from app.services.report_generation_budget import report_generation_admission

    async with report_generation_admission(str(user.id), global_concurrency=2, user_concurrency=1) as decision:
        if not decision.allowed:
            raise HTTPException(
                status_code=503 if decision.service_unavailable else 429,
                detail={"error_code": "REPORT_PREPARATION_BUSY", "message": "财报处理繁忙，请稍后重试。"},
                headers={"Retry-After": str(decision.retry_after_seconds or 30)},
            )
        yield


@router.post("/{report_id}/prepare", dependencies=[Depends(_admit_report_preparation)])
async def prepare_company_report(
    market: str, symbol: str, report_id: int, db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    """Prepare the selected filing for ordinary users through the existing PDF and index services."""
    from datetime import datetime, timezone
    from app.services.company_v2_report_pdf_service import company_v2_report_pdf_service
    from app.services.company_v2_pdf_text_parser import company_v2_pdf_text_parser
    from app.services.report_chat_status import get_report_chat_status

    doc = await _load_report(report_id=report_id, market=market, symbol=symbol, db=db)
    if not settings.enable_report_pdf or not settings.enable_report_rag:
        return _json({"ok": False, "message": "财报处理服务暂不可用，请稍后重试。"}, 503)
    readiness = await get_report_chat_status(db, symbol, datetime.now(timezone.utc), report_id=report_id)
    if readiness["status"] == "empty":
        return _json({"ok": False, "message": "该报告尚未正式披露或不属于所选股票。"}, 422)
    if readiness["status"] == "ready":
        return _json({"ok": True, **readiness})
    try:
        async with asyncio.timeout(100):
            downloaded = await company_v2_report_pdf_service.download_report(report_id, db)
            if not downloaded.get("ok"):
                if downloaded.get("error_code") == "PDF_STORAGE_LOW":
                    return _json({"ok": False, "status": "failed", "error_code": "PDF_STORAGE_LOW",
                                  "message": "报告存储空间不足，请先查看官方原文。"}, 503)
                return _json({"ok": False, "status": "failed", "message": "官方 PDF 下载失败，可打开原文核对后重试。"}, 502)
            parsed = await company_v2_pdf_text_parser.parse_report(report_id, db)
            if parsed.get("parse_status") == "ocr_required":
                return _json({"ok": False, "status": "ocr_required", "error_code": "PDF_OCR_REQUIRED",
                              "message": "原件没有可读取的文字层，需要先进行 OCR，再核对表格与数值。"}, 422)
            if not parsed.get("ok") or not (sidecar := _find_sidecar(doc)):
                return _json({"ok": False, "status": "failed", "message": "财报文本暂无法读取，请查看 PDF 原文或重试。"}, 422)
            indexed = await asyncio.to_thread(
                company_v2_report_rag_index_service.index_report,
                _descriptor_from_doc(doc, market, symbol), sidecar,
            )
            if not indexed.get("ok"):
                return _json({"ok": False, "status": "failed", "message": "财报问答准备未完成，请稍后重试。"}, 502)
            doc.rag_status = indexed["status"]
            doc.chunk_count = indexed.get("chunk_count", 0)
            await db.commit()
            await _invalidate_company_report_caches(market, symbol)
            return _json({"ok": True, "report_id": report_id, "status": "ready"})
    except TimeoutError:
        log.warning("report_prepare_timeout symbol=%s report_id=%s", symbol, report_id)
        await db.rollback()
        return _json({"ok": False, "status": "failed", "message": "财报处理超时，请刷新状态后重试。"}, 504)
    except Exception:
        log.exception("report_prepare_failed symbol=%s report_id=%s", symbol, report_id)
        await db.rollback()
        return _json({"ok": False, "status": "failed", "message": "财报处理暂未完成，请稍后重试。"}, 502)



@router.post("/{report_id}/rag/refresh")
async def refresh_company_v2_report_rag(
    market: str = Path(...),
    symbol: str = Path(...),
    report_id: int = Path(...),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    doc = await _load_report(report_id=report_id, market=market, symbol=symbol, db=db)
    if not doc.parsed or doc.parse_status not in {"parsed", "partial"}:
        return _json({"ok": False, "status": "failed", "error_code": "PDF_NOT_PARSED", "message": "PDF must be parsed before refresh"}, 412)
    sidecar = _find_sidecar(doc)
    if not sidecar:
        return _json({"ok": False, "status": "failed", "error_code": "PDF_NOT_PARSED", "message": "page sidecar unavailable"}, 412)
    job = company_v2_report_rag_index_manager.enqueue_refresh_index(_descriptor_from_doc(doc, market, symbol), sidecar)
    await _invalidate_company_report_caches(market, symbol)
    return _json({"ok": True, "report_id": report_id, "job_id": job["job_id"], "status": job["status"], "duplicate": job.get("duplicate", False)})


@router.delete("/{report_id}/rag/index")
async def delete_company_v2_report_rag_index(
    market: str = Path(...),
    symbol: str = Path(...),
    report_id: int = Path(...),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    await _load_report(report_id=report_id, market=market, symbol=symbol, db=db)
    result = company_v2_report_rag_index_manager.delete_index(report_id)
    await _invalidate_company_report_caches(market, symbol)
    return _json(result, 200 if result.get("ok") else 404)


@router.get("/{report_id}/rag/job")
async def get_company_v2_report_rag_job(
    market: str = Path(...),
    symbol: str = Path(...),
    report_id: int = Path(...),
    job_id: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    await _load_report(report_id=report_id, market=market, symbol=symbol, db=db)
    return _json(company_v2_report_rag_index_manager.get_index_progress(report_id, job_id))


@router.get("/{report_id}/rag/status")
async def get_company_v2_report_rag_status(
    market: str = Path(...),
    symbol: str = Path(...),
    report_id: int = Path(...),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    await _load_report(report_id=report_id, market=market, symbol=symbol, db=db)
    return _json(company_v2_report_rag_index_service.status(report_id))


@router.post("/{report_id}/rag/query")
async def query_company_v2_report_rag(
    body: ReportRagQueryBody = Body(...),
    market: str = Path(...),
    symbol: str = Path(...),
    report_id: int = Path(...),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    doc = await _load_report(report_id=report_id, market=market, symbol=symbol, db=db)
    status = company_v2_report_rag_index_service.status(report_id)
    if status["status"] not in {"indexed", "partial"}:
        return _json({"status": "failed", "error_code": "REPORT_NOT_INDEXED", "message": "Build the report QA index first"}, 409)
    result = company_v2_report_rag_answer_service.answer(
        report_id=report_id,
        question=body.question,
        top_k=body.top_k,
        language=body.language,
        answer_style=body.answer_style,
        symbol=symbol,
        report_year=doc.report_year,
    )
    return _json(result)


@router.post("/rag/compare")
async def compare_company_v2_report_rag(
    body: ReportComparisonRequest = Body(...),
    market: str = Path(...),
    symbol: str = Path(...),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    if market.upper() != "CN":
        return _json({"ok": False, "error_code": "UNSUPPORTED_MARKET", "message": "Only CN market is supported"}, 400)
    if len(set(body.report_ids)) != len(body.report_ids):
        return _json({"ok": False, "error_code": "DUPLICATE_REPORT_ID", "message": "report_ids must be unique"}, 422)

    docs: list[ReportDocument] = []
    for report_id in body.report_ids:
        result = await db.execute(select(ReportDocument).where(ReportDocument.id == report_id))
        doc: ReportDocument | None = result.scalars().first()
        if not doc:
            return _json({"ok": False, "error_code": "REPORT_NOT_FOUND", "message": "report_id not found"}, 404)
        if _symbol_from_ts_code(doc.ts_code) != symbol:
            return _json({"ok": False, "error_code": "REPORT_SYMBOL_MISMATCH", "message": "report_id does not belong to this symbol"}, 409)
        docs.append(doc)

    indexed_missing = [doc.id for doc in docs if not company_v2_report_rag_index_service.status(doc.id).get("status") in {"indexed", "partial"}]
    if indexed_missing:
        return _json({"ok": False, "error_code": "REPORT_NOT_INDEXED", "message": "All selected reports must be indexed", "missing_report_ids": indexed_missing}, 409)

    result = company_v2_report_comparison_answer_service.answer(
        symbol=symbol,
        report_ids=body.report_ids,
        question=body.question,
        comparison_mode=body.comparison_mode,
        top_k_per_report=body.top_k_per_report,
        answer_style=body.answer_style,
    )
    return _json(result)


@router.post("/{report_id}/financial-fusion/run")
async def run_company_v2_financial_fusion(
    body: FinancialFusionRunRequest = Body(...),
    market: str = Path(...),
    symbol: str = Path(...),
    report_id: int = Path(...),
    x_idempotency_key: str | None = Header(default=None, alias="X-Idempotency-Key"),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    doc = await _load_report(report_id=report_id, market=market, symbol=symbol, db=db)
    report_ready = _report_ready(doc)
    rag_ready = _rag_ready(report_id)
    structured_ready = _structured_ready(symbol, report_id, doc.report_year, doc.report_type)
    supported_fields = body.fields or []
    rollout = company_v2_financial_fusion_rollout_service.evaluate(
        symbol=symbol,
        report_id=report_id,
        report_ready=report_ready,
        rag_ready=rag_ready,
        structured_ready=structured_ready,
        supported_fields=supported_fields,
        cached=False,
        last_run_at=None,
    )
    if not report_ready:
        return _json({"ok": False, "status": "failed", "error_code": "PDF_NOT_PARSED", "message": "PDF must be parsed before fusion"}, 412)
    sidecar = _find_sidecar(doc)
    if not sidecar:
        return _json({"ok": False, "status": "failed", "error_code": "PDF_NOT_PARSED", "message": "page sidecar unavailable"}, 412)
    if not rollout["eligible"]:
        return _json({
            "ok": False,
            "status": "ineligible",
            "reason": rollout["reason"],
            "rollout": rollout,
            "eligible": False,
            "report_ready": report_ready,
            "rag_ready": rag_ready,
            "structured_ready": structured_ready,
        })
    timeout_seconds = int(getattr(settings, "company_v2_financial_fusion_timeout_seconds", 60))
    try:
        payload = await asyncio.wait_for(
            asyncio.to_thread(
                company_v2_financial_evidence_fusion_service.run,
                market=market,
                symbol=symbol,
                report_id=report_id,
                report_year=int(doc.report_year or 0),
                report_type=doc.report_type or "annual",
                fields=body.fields or [],
                refresh=body.refresh,
                sidecar_path=sidecar,
                source_url=_report_source_url(doc),
                pdf_hash=doc.file_sha256,
                parse_version=doc.parse_status or "parsed",
                embedding_version=company_v2_report_rag_index_service.status(report_id).get("embedding_version"),
                structured_data_version=None,
                field_definition_registry_version=getattr(settings, "company_v2_financial_fusion_field_definition_registry_version", "v1"),
                tolerance_version=getattr(settings, "company_v2_financial_fusion_tolerance_version", "v1"),
                report_ready=report_ready,
                rag_ready=rag_ready,
                structured_ready=structured_ready,
                enforce_rollout=True,
                idempotency_key=x_idempotency_key,
                timeout_seconds=timeout_seconds,
            ),
            timeout=timeout_seconds,
        )
    except asyncio.TimeoutError:
        company_v2_financial_fusion_metrics.inc("fusion_timeout_total")
        company_v2_financial_fusion_circuit_breaker.trip("request_timeout")
        return _json({
            "ok": False,
            "status": "timed_out",
            "reason": "TIMEOUT",
            "timeout_seconds": timeout_seconds,
            "rollout": rollout,
            "eligible": rollout["eligible"],
        }, 504)
    return _json({"ok": True, **payload})


@router.get("/{report_id}/financial-fusion")
async def get_company_v2_financial_fusion(
    market: str = Path(...),
    symbol: str = Path(...),
    report_id: int = Path(...),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    await _load_report(report_id=report_id, market=market, symbol=symbol, db=db)
    return _json({"ok": True, **company_v2_financial_evidence_fusion_service.get(report_id)})


@router.get("/{report_id}/financial-fusion/eligibility")
async def get_company_v2_financial_fusion_eligibility(
    market: str = Path(...),
    symbol: str = Path(...),
    report_id: int = Path(...),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    doc = await _load_report(report_id=report_id, market=market, symbol=symbol, db=db)
    report_ready = _report_ready(doc)
    rag_ready = _rag_ready(report_id)
    fusion_snapshot = company_v2_financial_evidence_fusion_service.get(report_id)
    structured_ready = _structured_ready(symbol, report_id, doc.report_year, doc.report_type)
    rollout = company_v2_financial_fusion_rollout_service.evaluate(
        symbol=symbol,
        report_id=report_id,
        report_ready=report_ready,
        rag_ready=rag_ready,
        structured_ready=structured_ready,
        cached=bool(fusion_snapshot.get("fields")),
        last_run_at=fusion_snapshot.get("generated_at"),
        supported_fields=[
            "revenue",
            "net_profit",
            "net_profit_parent",
            "operating_cashflow",
            "total_assets",
            "equity_parent",
            "eps_basic",
            "roe_weighted",
            "total_share",
            "float_share",
        ],
    )
    return _json(
        {
            "ok": True,
            "report_ready": report_ready,
            "rag_ready": rag_ready,
            "structured_ready": structured_ready,
            "supported_fields": [
                "revenue",
                "net_profit",
                "net_profit_parent",
                "operating_cashflow",
                "total_assets",
                "equity_parent",
                "eps_basic",
                "roe_weighted",
                "total_share",
                "float_share",
            ],
            "cached": bool(fusion_snapshot.get("fields")) if fusion_snapshot else False,
            "last_run_at": fusion_snapshot.get("generated_at") if fusion_snapshot else None,
            "rollout": rollout,
            **rollout,
        }
    )


@router.get("/{report_id}/financial-fusion/health")
async def get_company_v2_financial_fusion_health(
    market: str = Path(...),
    symbol: str = Path(...),
    report_id: int = Path(...),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    await _load_report(report_id=report_id, market=market, symbol=symbol, db=db)
    return _json({"ok": True, **company_v2_financial_fusion_health_service.health()})


@router.get("/{report_id}/financial-fusion/{field_name}")
async def get_company_v2_financial_fusion_field(
    market: str = Path(...),
    symbol: str = Path(...),
    report_id: int = Path(...),
    field_name: str = Path(...),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    await _load_report(report_id=report_id, market=market, symbol=symbol, db=db)
    return _json({"ok": True, **company_v2_financial_evidence_fusion_service.get_field(report_id, field_name)})
