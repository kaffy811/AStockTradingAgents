from __future__ import annotations

import asyncio
import json
import hashlib
import re
import uuid
from pathlib import Path as FsPath
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Body, Depends, Path, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.config import settings
from app.core.database import get_db
from app.dependencies import get_optional_user
from app.models.user import User
from app.models.report_document import ReportDocument
from app.services.report_document_classifier import (
    KIND_ANNUAL_FULL,
    KIND_SEMI_ANNUAL_FULL,
    KIND_QUARTERLY,
    classify_report_document,
)
from app.services.company_v2_ai_verification_response import (
    build_ai_verify_error_payload,
    sanitize_ai_verification_payload,
)
from app.services.company_v2_financial_fusion_circuit_breaker import company_v2_financial_fusion_circuit_breaker
from app.services.company_v2_financial_fusion_health_service import company_v2_financial_fusion_health_service
from app.services.company_v2_financial_fusion_metrics import company_v2_financial_fusion_metrics
from app.services.company_v2_financial_fusion_review_queue import company_v2_financial_fusion_review_queue
from app.services.company_v2_debug_service import MODULE_KEYS, company_v2_debug_service
from app.services.company_v2_report_pdf_service import validate_cninfo_pdf_url
from app.services.company_v2_snapshot_cache_service import company_v2_snapshot_cache_service

router = APIRouter(prefix="/api/v2/company", tags=["company-v2-debug"])

_VALID_PROVIDERS = {"baostock", "akshare", "tencent", "sina", "eastmoney", "pdf", "cninfo", "sse", "szse", "pdf_metrics"}

_ALLOWED_PDF_HOSTS = frozenset(["static.cninfo.com.cn", "www.cninfo.com.cn", "cninfo.com.cn"])
_REPORT_VERIFICATION_CACHE: dict[int, dict[str, Any]] = {}
_REPORT_AI_VERIFICATION_CACHE: dict[str, dict[str, Any]] = {}


def _is_dev_or_admin(user: User | None) -> bool:
    env = getattr(settings, "app_env", "development").lower()
    if env in ("development", "dev", "local", "test", "testing"):
        return True
    return user is not None


def _json(data: Any, status_code: int = 200) -> JSONResponse:
    return JSONResponse(content=data, status_code=status_code)


_PUBLIC_PERIOD_TYPES = frozenset({"annual", "quarterly", "point_in_time", "unknown"})
_PUBLIC_HISTORY_SOURCES = frozenset({"baostock", "tushare", "cninfo"})
_PUBLIC_TRUNCATION_REASONS = frozenset({
    "", "PROVIDER_EMPTY", "LIST_DATE_UNKNOWN", "PROVIDER_HISTORY_LIMIT",
})
_PUBLIC_HISTORY_FIELDS_BY_MODULE = {
    "profitability": frozenset({"period", "roe", "gross_margin", "net_margin", "net_profit"}),
    "growth": frozenset({
        "period", "main_business_revenue", "net_profit", "net_profit_yoy",
        "parent_net_profit_yoy", "equity_yoy", "asset_yoy", "eps_yoy",
    }),
    "cashflow_quality": frozenset({"period", "ocf_to_np", "ocf_to_revenue"}),
    "solvency": frozenset({
        "period", "current_ratio", "quick_ratio", "cash_ratio", "debt_ratio",
        "equity_multiplier",
    }),
    "operation_capability": frozenset({
        "period", "asset_turnover", "inventory_turnover", "receivable_turnover",
    }),
    "dupont": frozenset({
        "period", "roe", "net_margin", "asset_turnover", "equity_multiplier",
        "dupont_formula_status",
    }),
}
_PUBLIC_WARNING_MESSAGES = {
    "CFO_TO_NP_DENOMINATOR_SENSITIVE": "经营现金流与净利润比值可能受低基数或符号变化影响。",
    "DUPONT_FORMULA_MISMATCH": "指标口径或期间不一致，暂不进行杜邦拆解。",
    "FIELD_CONFLICT": "不同公开来源的指标口径存在差异。",
    "OUTLIER_REQUIRES_REVIEW": "部分历史指标超出常见范围，需核对披露口径。",
}
_PUBLIC_OUTLIER_STATUSES = frozenset({"normal", "extreme"})
_PUBLIC_MODULE_STATUSES = {
    "completeness": frozenset({"complete", "partial", "unavailable", "not_applicable"}),
    "semantic": frozenset({"normal", "warning", "conflict"}),
    "outlier": _PUBLIC_OUTLIER_STATUSES,
    "formula": frozenset({"match", "mismatch", "not_checked", "not_applicable"}),
}
_PUBLIC_HISTORY_REASON_CODES = frozenset({
    "DATA_NOT_AVAILABLE", "PROVIDER_EMPTY", "PROVIDER_TIMEOUT",
    "PROVIDER_PERMISSION_DENIED", "PROVIDER_SCHEMA_ERROR",
})

_PUBLIC_EOD_FIELDS_BY_MODULE = {
    "profile": frozenset({"name", "fullname", "exchange", "industry", "list_date", "list_status"}),
    "quote": frozenset({"open", "high", "low", "close", "pre_close", "change", "pct_chg", "vol", "amount"}),
    "valuation": frozenset({
        "close", "pe", "pe_ttm", "pb", "ps", "ps_ttm", "dv_ratio", "dv_ttm",
        "turnover_rate", "turnover_rate_f", "volume_ratio", "total_mv", "circ_mv",
    }),
    "financial": frozenset({
        "eps", "bps", "roe", "roe_waa", "roa", "roic", "grossprofit_margin",
        "netprofit_margin", "current_ratio", "quick_ratio", "debt_to_assets",
        "assets_turn", "inv_turn", "ar_turn", "netprofit_yoy", "tr_yoy", "or_yoy",
    }),
    "index_comparison": frozenset({"close", "change", "pct_chg"}),
}


def _public_warning(value: Any, allowed_fields: frozenset[str]) -> dict[str, Any] | None:
    """Return only locally-authored public warning text and approved enum values."""
    if not isinstance(value, dict):
        return None
    code = str(value.get("code") or "")
    message = _PUBLIC_WARNING_MESSAGES.get(code)
    if message is None:
        return None
    result: dict[str, Any] = {"code": code, "message": message}
    field = value.get("field")
    if isinstance(field, str) and field in allowed_fields:
        result["field"] = field
    outlier_status = value.get("outlier_status")
    if outlier_status in _PUBLIC_OUTLIER_STATUSES:
        result["outlier_status"] = outlier_status
    return result


def _public_financial_record(value: Any, module_key: str) -> dict[str, Any]:
    """Project one history row through a module-specific positive allowlist."""
    if not isinstance(value, dict):
        return {}
    allowed_fields = _PUBLIC_HISTORY_FIELDS_BY_MODULE.get(module_key, frozenset())
    result = {
        key: value[key]
        for key in allowed_fields
        if key in value and (value[key] is None or isinstance(value[key], (str, int, float, bool)))
    }
    warnings = [
        warning
        for item in (value.get("warnings") or [])
        if (warning := _public_warning(item, allowed_fields)) is not None
    ] if isinstance(value.get("warnings"), list) else []
    if warnings:
        result["warnings"] = warnings
    return result


def _public_status(value: Any, kind: str) -> str | None:
    return value if value in _PUBLIC_MODULE_STATUSES[kind] else None


def _public_module_message(module: dict[str, Any]) -> str:
    if _public_status(module.get("formula_status"), "formula") == "mismatch":
        return _PUBLIC_WARNING_MESSAGES["DUPONT_FORMULA_MISMATCH"]
    if _public_status(module.get("semantic_status"), "semantic") == "conflict":
        return _PUBLIC_WARNING_MESSAGES["FIELD_CONFLICT"]
    if _public_status(module.get("outlier_status"), "outlier") == "extreme":
        return _PUBLIC_WARNING_MESSAGES["OUTLIER_REQUIRES_REVIEW"]
    return ""


def _public_history_payload(data: dict[str, Any], market: str, symbol: str) -> dict[str, Any]:
    """Build the anonymous Company page contract without debug/provider internals."""
    public_modules: dict[str, Any] = {}
    all_fields: dict[str, bool] = {}
    top_warnings: list[dict[str, Any]] = []
    for module_key, module in (data.get("modules") or {}).items():
        if not isinstance(module, dict) or module_key not in _PUBLIC_HISTORY_FIELDS_BY_MODULE:
            continue
        history = [_public_financial_record(row, module_key) for row in (module.get("history") or []) if isinstance(row, dict)]
        latest = _public_financial_record(module.get("latest") or {}, module_key)
        fields = sorted({key for row in [*history, latest] for key, value in row.items() if key != "warnings" and value not in (None, "")})
        availability = {field: any(row.get(field) not in (None, "") for row in [*history, latest]) for field in fields}
        all_fields.update(availability)
        warnings = [warning for row in [*history, latest] for warning in (row.get("warnings") or [])]
        top_warnings.extend(warnings)
        periods_count = (module.get("history_coverage") or {}).get("periods_count")
        coverage = {"periods_count": periods_count if isinstance(periods_count, int) else len(history)}
        source = module.get("provider")
        if source not in _PUBLIC_HISTORY_SOURCES:
            source = "public_company_financials"
        reason_code = module.get("reason_code")
        if reason_code not in _PUBLIC_HISTORY_REASON_CODES:
            reason_code = None
        public_modules[module_key] = {
            "history": history,
            "latest": latest,
            "period_type": module.get("period_type") if module.get("period_type") in _PUBLIC_PERIOD_TYPES else "unknown",
            "module_status": {
                "data_success": bool(module.get("data_success")),
                "completeness": _public_status(module.get("completeness_status"), "completeness"),
                "semantic": _public_status(module.get("semantic_status"), "semantic"),
                "outlier": _public_status(module.get("outlier_status"), "outlier"),
                "formula": _public_status(module.get("formula_status"), "formula"),
            },
            "source": source,
            "as_of": latest.get("period") or latest.get("period_end") or data.get("generated_at"),
            "coverage": coverage,
            "field_availability": availability,
            "warnings": warnings,
            "reason_code": reason_code,
            "data_success": bool(module.get("data_success")),
            "history_coverage": coverage,
            "completeness_status": _public_status(module.get("completeness_status"), "completeness"),
            "semantic_status": _public_status(module.get("semantic_status"), "semantic"),
            "outlier_status": _public_status(module.get("outlier_status"), "outlier"),
            "formula_status": _public_status(module.get("formula_status"), "formula"),
            "user_message": _public_module_message(module),
        }
    success_count = sum(1 for module in public_modules.values() if module["module_status"]["data_success"])
    return {
        "ok": success_count > 0,
        "market": market.upper(),
        "symbol": symbol,
        "period": data.get("period") if data.get("period") in {"annual", "quarterly", "all"} else None,
        "start_year": data.get("start_year") if isinstance(data.get("start_year"), int) else None,
        "end_year": data.get("end_year") if isinstance(data.get("end_year"), int) else None,
        "modules": public_modules,
        "module_status": {"available": success_count, "total": len(public_modules)},
        "source": sorted({module["source"] for module in public_modules.values()}),
        "as_of": data.get("generated_at"),
        "coverage": {
            "history_range_label": data.get("history_range_label"),
            "history_start": data.get("history_start"),
            "history_end": data.get("history_end"),
            "history_truncated": data.get("history_truncated"),
        },
        "field_availability": all_fields,
        "warnings": top_warnings,
        "reason_code": None if success_count else "DATA_NOT_AVAILABLE",
        "history_range_label": data.get("history_range_label") or "",
        "history_truncated": bool(data.get("history_truncated")),
        "truncation_reason": data.get("truncation_reason") if data.get("truncation_reason") in _PUBLIC_TRUNCATION_REASONS else None,
    }


def _public_eod_fact(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict) or not isinstance(value.get("value"), (str, int, float, bool)):
        return None
    return {
        "value": value["value"],
        "unit": value.get("unit") if isinstance(value.get("unit"), str) or value.get("unit") is None else None,
        "as_of": value.get("as_of") if isinstance(value.get("as_of"), str) or value.get("as_of") is None else None,
        "source": "tushare",
        "source_status": "verified",
        "freshness": value.get("freshness") if isinstance(value.get("freshness"), str) else "unavailable",
        "field_availability": "available",
        "reason_code": None,
    }


def _public_eod_payload(value: Any, market: str, symbol: str) -> dict[str, Any]:
    """Project the gateway result into the anonymous EOD response DTO."""
    data = value if isinstance(value, dict) else {}
    public_modules: dict[str, Any] = {}
    for module_key, allowed_fields in _PUBLIC_EOD_FIELDS_BY_MODULE.items():
        module = (data.get("modules") or {}).get(module_key)
        if not isinstance(module, dict):
            continue
        facts = {
            field: fact
            for field in allowed_fields
            if (fact := _public_eod_fact((module.get("fields") or {}).get(field))) is not None
        }
        status = module.get("status") if module.get("status") in {"fulfilled", "unavailable"} else "unavailable"
        public_modules[module_key] = {
            "status": status,
            "source": "tushare",
            "source_status": module.get("source_status") if module.get("source_status") in {
                "verified", "credential", "permission", "network", "http", "schema", "empty_result",
            } else "unavailable",
            "as_of": module.get("as_of") if isinstance(module.get("as_of"), str) or module.get("as_of") is None else None,
            "freshness": module.get("freshness") if isinstance(module.get("freshness"), str) else "unavailable",
            "fields": facts,
            "field_availability": {field: field in facts for field in allowed_fields},
            "reason_code": module.get("reason_code") if module.get("reason_code") in {
                None, "RATE_LIMITED", "PROVIDER_PERMISSION_DENIED", "PROVIDER_CREDENTIAL_ERROR",
                "PROVIDER_NETWORK_ERROR", "PROVIDER_HTTP_ERROR", "PROVIDER_SCHEMA_ERROR", "DATA_NOT_AVAILABLE",
            } else "DATA_NOT_AVAILABLE",
            "warnings": [],
        }
    available = sum(module["status"] == "fulfilled" for module in public_modules.values())
    fulfillment = "fulfilled" if public_modules and available == len(public_modules) else ("partial" if available else "unavailable")
    return {
        "ok": bool(available),
        "market": market.upper(),
        "symbol": symbol,
        "fulfillment": fulfillment,
        "reason_code": None if available else "DATA_NOT_AVAILABLE",
        "source": "tushare",
        "as_of": data.get("as_of") if isinstance(data.get("as_of"), str) or data.get("as_of") is None else None,
        "freshness": "latest_available_eod_not_realtime",
        "modules": public_modules,
        "field_availability": {key: module["status"] == "fulfilled" for key, module in public_modules.items()},
        "warnings": ["盘后数据可能延迟；本响应不包含实时或分钟行情。"],
    }


def _company_v2_cache_key(market: str, symbol: str, period: str, *parts: str) -> str:
    return company_v2_snapshot_cache_service.make_company_key(
        "company_v2",
        market.upper(),
        symbol,
        period,
        *parts,
        version="v4",
    )


def _company_reports_cache_key(market: str, symbol: str, report_type: str) -> str:
    return company_v2_snapshot_cache_service.make_company_key(
        "company_reports",
        market.upper(),
        symbol,
        report_type or "annual",
        version="v3",
    )


async def _invalidate_company_v2_caches(market: str, symbol: str) -> dict[str, int]:
    market = market.upper()
    ts_code = _ts_code(symbol)
    return await company_v2_snapshot_cache_service.invalidate_patterns([
        f"company_v2:{market}:{symbol}:*",
        f"company_reports:{market}:{symbol}:*",
        f"company_history:{market}:{symbol}:*",
        f"cv2:full:{ts_code}:*",
        f"cv2:history:{ts_code}:*",
        f"cv2:provider:{ts_code}:*",
    ])


async def _build_full_payload(
    market: str,
    symbol: str,
    *,
    include_raw: bool,
    providers: list[str] | None,
    force_refresh: bool,
    max_raw_chars: int,
    db: AsyncSession | None,
    max_validation_checks: int | None,
    history: bool,
    period: str,
    start_year: int | None,
    end_year: int | None,
    effective_profile: str,
) -> dict[str, Any]:
    from app.services.company_v2_response_profile import apply_response_profile

    data = await company_v2_debug_service.build_full(
        market, symbol,
        include_raw=include_raw and effective_profile != "page",
        providers=providers,
        force_refresh=force_refresh,
        max_raw_chars=max_raw_chars,
        db=db,
        max_validation_checks=max_validation_checks,
        history=history,
        period=period if period in ("annual", "quarterly", "all") else "annual",
        start_year=start_year,
        end_year=end_year,
    )
    return apply_response_profile(data, effective_profile)


def _parse_providers(value: str | None) -> list[str] | None:
    if not value:
        return None
    return [p.strip() for p in value.split(",") if p.strip() in _VALID_PROVIDERS]


def _allow_raw(include_raw: bool, user: User | None) -> bool:
    env = getattr(settings, "app_env", "development").lower()
    if env in ("development", "dev", "local", "test", "testing"):
        return include_raw
    return include_raw and user is not None


def _financial_fusion_debug_guard(user: User | None) -> bool:
    return settings.enable_company_v2_debug_api and _is_dev_or_admin(user)


def _validate_manual_pdf_url(url: str) -> tuple[bool, str]:
    """Strict whitelist validation for manually submitted PDF URLs."""
    if not url:
        return False, "empty URL"
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False, "only http/https allowed"
    host = (parsed.hostname or "").lower()
    if host not in _ALLOWED_PDF_HOSTS:
        return False, f"host {host!r} not in whitelist"
    if re.match(r"^(127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)", host):
        return False, "internal address blocked"
    path_upper = (parsed.path or "").upper()
    if not path_upper.endswith(".PDF"):
        return False, "URL must end with .PDF"
    return True, "ok"


@router.get("/{market}/{symbol}/debug/full")
async def debug_full(
    market: str = Path(...),
    symbol: str = Path(...),
    include_raw: bool = Query(False),
    providers: str | None = Query(None),
    force_refresh: bool = Query(False),
    max_raw_chars: int = Query(20000, ge=1000, le=100000),
    max_validation_checks: int | None = Query(None, ge=1, le=500),
    history: bool = Query(False),
    period: str = Query("annual", description="annual | quarterly | all"),
    start_year: int | None = Query(None),
    end_year: int | None = Query(None),
    profile: str = Query("debug", description="page | debug（page 为轻量生产展示）"),
    user: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    if not settings.enable_company_v2_debug_api or not _is_dev_or_admin(user):
        return _json({"ok": False, "error_code": "AUTH_REQUIRED", "message": "CompanyV2 debug API is disabled"}, 403)
    try:
        effective_profile = profile if profile in ("page", "debug") else "debug"
        # apply_response_profile is called by _build_full_payload after cache-safe construction.
        parsed_providers = _parse_providers(providers)
        allow_raw = _allow_raw(include_raw, user) and effective_profile != "page"
        cacheable = effective_profile == "page" and not allow_raw and not parsed_providers
        clean_period = period if period in ("annual", "quarterly", "all") else "annual"
        cache_key = _company_v2_cache_key(
            market,
            symbol,
            clean_period,
            "history" if history else "snapshot",
            str(start_year or ""),
            str(end_year or ""),
        )
        if cacheable:
            cached, swr_status, _cache_status = await company_v2_snapshot_cache_service.get_swr(cache_key, force_refresh=force_refresh)
            if swr_status in {"fresh", "stale"} and isinstance(cached, dict):
                payload = dict(cached)
                payload["cache_status"] = swr_status
                if swr_status == "stale":
                    token = await company_v2_snapshot_cache_service.acquire_refresh_lock(cache_key, ttl=15)
                    if token:
                        asyncio.create_task(_refresh_full_payload_cache(
                            cache_key,
                            token,
                            market,
                            symbol,
                            max_raw_chars=max_raw_chars,
                            max_validation_checks=max_validation_checks,
                            history=history,
                            period=clean_period,
                            start_year=start_year,
                            end_year=end_year,
                        ))
                return _json(payload)

        data = await _build_full_payload(
            market,
            symbol,
            include_raw=allow_raw,
            providers=parsed_providers,
            force_refresh=force_refresh,
            max_raw_chars=max_raw_chars,
            db=db,
            max_validation_checks=max_validation_checks,
            history=history,
            period=clean_period,
            start_year=start_year,
            end_year=end_year,
            effective_profile=effective_profile,
        )
        if cacheable and isinstance(data, dict) and not data.get("error_code"):
            await company_v2_snapshot_cache_service.set_swr(cache_key, data, fresh_ttl=20 * 60, stale_ttl=20 * 60)
            data["cache_status"] = "miss"
        return _json(data)
    except Exception as exc:
        return _json({"ok": False, "error_code": "MAPPING_ERROR", "message": str(exc)[:500]}, 200)


async def _refresh_full_payload_cache(
    cache_key: str,
    token: str,
    market: str,
    symbol: str,
    *,
    max_raw_chars: int,
    max_validation_checks: int | None,
    history: bool,
    period: str,
    start_year: int | None,
    end_year: int | None,
) -> None:
    try:
        async for db in get_db():
            data = await _build_full_payload(
                market,
                symbol,
                include_raw=False,
                providers=None,
                force_refresh=True,
                max_raw_chars=max_raw_chars,
                db=db,
                max_validation_checks=max_validation_checks,
                history=history,
                period=period,
                start_year=start_year,
                end_year=end_year,
                effective_profile="page",
            )
            if isinstance(data, dict) and not data.get("error_code"):
                await company_v2_snapshot_cache_service.set_swr(cache_key, data, fresh_ttl=20 * 60, stale_ttl=20 * 60)
            break
    finally:
        await company_v2_snapshot_cache_service.release_refresh_lock(cache_key, token)


@router.get("/{market}/{symbol}/debug/module/{module_key}")
async def debug_module(
    market: str = Path(...),
    symbol: str = Path(...),
    module_key: str = Path(...),
    include_raw: bool = Query(False),
    providers: str | None = Query(None),
    force_refresh: bool = Query(False),
    max_raw_chars: int = Query(20000, ge=1000, le=100000),
    max_validation_checks: int | None = Query(None, ge=1, le=500),
    user: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    if not settings.enable_company_v2_debug_api or not _is_dev_or_admin(user):
        return _json({"ok": False, "error_code": "AUTH_REQUIRED", "message": "CompanyV2 debug API is disabled"}, 403)
    if module_key not in MODULE_KEYS:
        return _json({"ok": False, "error_code": "MODULE_NOT_FOUND", "message": f"Unknown module_key: {module_key}"}, 200)
    try:
        env = await company_v2_debug_service.build_module(
            market, symbol, module_key,
            include_raw=_allow_raw(include_raw, user),
            providers=_parse_providers(providers),
            force_refresh=force_refresh,
            max_raw_chars=max_raw_chars,
            db=db,
            max_validation_checks=max_validation_checks,
        )
        return _json(env.model_dump())
    except Exception as exc:
        return _json({"ok": False, "error_code": "MAPPING_ERROR", "message": str(exc)[:500]}, 200)


@router.get("/{market}/{symbol}/debug/provider/{provider}")
async def debug_provider(
    market: str = Path(...),
    symbol: str = Path(...),
    provider: str = Path(...),
    include_raw: bool = Query(False),
    force_refresh: bool = Query(False),
    max_raw_chars: int = Query(20000, ge=1000, le=100000),
    max_validation_checks: int | None = Query(None, ge=1, le=500),
    user: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    if not settings.enable_company_v2_debug_api or not _is_dev_or_admin(user):
        return _json({"ok": False, "error_code": "AUTH_REQUIRED", "message": "CompanyV2 debug API is disabled"}, 403)
    if provider not in _VALID_PROVIDERS:
        return _json({"ok": False, "error_code": "PROVIDER_EMPTY", "message": f"Unsupported provider: {provider}"}, 200)
    module_key = "report_documents" if provider in {"cninfo", "sse", "szse", "pdf", "pdf_metrics"} else "quote_overview"
    if provider in {"baostock", "akshare"}:
        module_key = "profitability"
    env = await company_v2_debug_service.build_module(
        market, symbol, module_key,
        include_raw=_allow_raw(include_raw, user),
        providers=[provider],
        force_refresh=force_refresh,
        max_raw_chars=max_raw_chars,
        db=db,
        max_validation_checks=max_validation_checks,
    )
    return _json(env.model_dump())


@router.post("/{market}/{symbol}/debug/refresh")
async def debug_refresh(
    market: str = Path(...),
    symbol: str = Path(...),
    user: User | None = Depends(get_optional_user),
) -> JSONResponse:
    if not settings.enable_company_v2_debug_api or not _is_dev_or_admin(user):
        return _json({"ok": False, "error_code": "AUTH_REQUIRED", "message": "CompanyV2 debug API is disabled"}, 403)
    prefix = f"company_v2:{market.upper()}:{symbol}:"
    keys = [f"{prefix}{module_key}" for module_key in MODULE_KEYS]
    for key in keys:
        await company_v2_debug_service._write_cache(key, {}, 1)
    invalidated = await _invalidate_company_v2_caches(market, symbol)
    return _json({"ok": True, "market": market.upper(), "symbol": symbol, "refreshed_keys": keys, "invalidated": invalidated})


# ── Financial Fusion Monitoring / Admin ─────────────────────────────────────


@router.get("/debug/financial-fusion/health")
async def debug_financial_fusion_health(user: User | None = Depends(get_optional_user)) -> JSONResponse:
    if not _financial_fusion_debug_guard(user):
        return _json({"ok": False, "error_code": "AUTH_REQUIRED", "message": "CompanyV2 debug API is disabled"}, 403)
    return _json({"ok": True, **company_v2_financial_fusion_health_service.health()})


@router.get("/debug/financial-fusion/metrics")
async def debug_financial_fusion_metrics(user: User | None = Depends(get_optional_user)) -> JSONResponse:
    if not _financial_fusion_debug_guard(user):
        return _json({"ok": False, "error_code": "AUTH_REQUIRED", "message": "CompanyV2 debug API is disabled"}, 403)
    return _json({"ok": True, "metrics": company_v2_financial_fusion_metrics.snapshot()})


@router.get("/debug/financial-fusion/circuit")
async def debug_financial_fusion_circuit(user: User | None = Depends(get_optional_user)) -> JSONResponse:
    if not _financial_fusion_debug_guard(user):
        return _json({"ok": False, "error_code": "AUTH_REQUIRED", "message": "CompanyV2 debug API is disabled"}, 403)
    return _json({"ok": True, "circuit": company_v2_financial_fusion_circuit_breaker.snapshot()})


@router.post("/debug/financial-fusion/circuit/reset")
async def debug_financial_fusion_circuit_reset(user: User | None = Depends(get_optional_user)) -> JSONResponse:
    if not _financial_fusion_debug_guard(user):
        return _json({"ok": False, "error_code": "AUTH_REQUIRED", "message": "CompanyV2 debug API is disabled"}, 403)
    return _json({"ok": True, "circuit": company_v2_financial_fusion_circuit_breaker.reset(), "audit": "manual_reset"})


@router.get("/debug/financial-fusion/review-queue")
async def debug_financial_fusion_review_queue(user: User | None = Depends(get_optional_user)) -> JSONResponse:
    if not _financial_fusion_debug_guard(user):
        return _json({"ok": False, "error_code": "AUTH_REQUIRED", "message": "CompanyV2 debug API is disabled"}, 403)
    return _json({"ok": True, "items": company_v2_financial_fusion_review_queue.list()})


# ── Report Timeline Endpoints ────────────────────────────────────────────────


async def _build_persisted_reports_payload(
    db: AsyncSession,
    market: str,
    symbol: str,
    *,
    report_type: str,
) -> dict[str, Any]:
    if market.upper() != "CN":
        return {"ok": True, "reports": [], "total": 0, "message": "Only CN market supported"}
    persisted = await _list_persisted_report_documents(db, symbol, report_type=report_type)
    if persisted:
        state = "persisted_found"
    else:
        state = "empty"
    view_model = _reports_view_model(persisted, state=state)
    return {
        "ok": True,
        "symbol": symbol,
        "market": market.upper(),
        "reports": persisted,
        "timeline": persisted,
        "total": len(persisted),
        "documents_count": len(persisted),
        "annual_reports_count": sum(1 for item in persisted if item.get("report_type") == "annual"),
        "quarterly_reports_count": sum(1 for item in persisted if item.get("report_type") != "annual"),
        "from_cache": False,
        **view_model,
    }


async def _refresh_reports_cache(
    cache_key: str,
    token: str,
    market: str,
    symbol: str,
    report_type: str,
) -> None:
    try:
        async for db in get_db():
            payload = await _build_persisted_reports_payload(db, market, symbol, report_type=report_type)
            ttl = 30 * 60 if payload.get("reports") else 60
            await company_v2_snapshot_cache_service.set_swr(cache_key, payload, fresh_ttl=ttl, stale_ttl=30 * 60)
            break
    finally:
        await company_v2_snapshot_cache_service.release_refresh_lock(cache_key, token)


@router.get("/{market}/{symbol}/reports")
async def get_reports(
    market: str = Path(...),
    symbol: str = Path(...),
    start_year: int = Query(default=None),
    end_year: int = Query(default=None),
    report_type: str = Query(default="annual"),
    user: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    """返回 CNINFO 年报/季报时间线。"""
    cache_key = _company_reports_cache_key(market, symbol, report_type)
    cached, swr_status, _cache_status = await company_v2_snapshot_cache_service.get_swr(cache_key)
    if swr_status in {"fresh", "stale"} and isinstance(cached, dict):
        payload = dict(cached)
        payload["cache_status"] = swr_status
        payload["from_cache"] = True
        if swr_status == "stale":
            token = await company_v2_snapshot_cache_service.acquire_refresh_lock(cache_key, ttl=15)
            if token:
                asyncio.create_task(_refresh_reports_cache(cache_key, token, market, symbol, report_type))
        return _json(payload)
    payload = await _build_persisted_reports_payload(db, market, symbol, report_type=report_type)
    ttl = 30 * 60 if payload.get("reports") else 60
    if market.upper() == "CN":
        await company_v2_snapshot_cache_service.set_swr(cache_key, payload, fresh_ttl=ttl, stale_ttl=30 * 60)
    payload["cache_status"] = "miss"
    return _json(payload)


@router.get("/{market}/{symbol}/reports/discover")
@router.post("/{market}/{symbol}/reports/discover")
async def discover_reports(
    market: str = Path(...),
    symbol: str = Path(...),
    start_year: int = Query(default=None),
    end_year: int = Query(default=None),
    report_type: str = Query(default="annual"),
    force_refresh: bool = Query(default=False),
    user: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    """触发 CNINFO 年报/季报发现。GET 用于轮询状态，POST 用于触发刷新。"""
    if market.upper() != "CN":
        return _json({"ok": False, "error_code": "UNSUPPORTED_MARKET", "message": "Only CN market supported"})
    from app.services.cninfo_report_discovery_agent import cninfo_report_discovery_agent
    report_types = None if report_type in ("all", "", None) else [report_type]
    result = await cninfo_report_discovery_agent.discover(
        market, symbol,
        start_year=start_year,
        end_year=end_year,
        report_types=report_types,
        force_refresh=force_refresh,
    )
    if not result.get("ok"):
        return _json(result, 503)
    reports = result.get("reports") or []
    try:
        reports = await _persist_report_documents(db, symbol, reports)
    except Exception as exc:
        await db.rollback()
        return _json({"ok": False, "error_code": "REPORT_SAVE_FAILED", "message": "报告保存未完成，请稍后重试。"}, 503)
    await _invalidate_company_v2_caches(market, symbol)
    view_model = _reports_view_model(reports, state="discovered" if reports else "empty", errors=result.get("errors", []))
    return _json({
        "ok": True,
        "symbol": symbol,
        "market": market.upper(),
        "reports": reports,
        "timeline": reports,
        "total_found": len(reports),
        "documents_count": len(reports),
        "annual_reports_count": result.get("annual_reports_count", 0),
        "quarterly_reports_count": result.get("quarterly_reports_count", 0),
        "from_cache": result.get("from_cache", False),
        **view_model,
        "discovery_method": "cninfo_his_announcement_query",
    })


class ManualReportBody(BaseModel):
    pdf_url: str
    title: str = ""
    report_year: int = 0
    announcement_date: str = ""
    source: str = "manual"


class AIVerificationBody(BaseModel):
    report_year: int | None = None
    report_type: str | None = None
    target_fields: list[str] | None = None
    confidence_threshold: float = 0.75
    force_refresh: bool = False


def _strip_sensitive_report_payload(data: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in data.items() if k not in {"local_path", "path"}}


def _report_view_state(symbol: str, report: dict[str, Any]) -> dict[str, Any]:
    source_url = report.get("pdf_url") or report.get("source_url") or ""
    url_whitelist_valid, _reason = validate_cninfo_pdf_url(source_url)
    return {
        "source_url": source_url or None,
        "report_view_ready": bool(source_url and url_whitelist_valid and (report.get("symbol") in {None, "", symbol})),
        "url_whitelist_valid": url_whitelist_valid,
        "canonical_report": bool(source_url),
    }


def _reports_view_model(reports: list[dict[str, Any]], *, state: str, errors: list[str] | None = None) -> dict[str, Any]:
    annual_count = sum(1 for item in reports if (item.get("report_type") or "annual") == "annual")
    chunk_count = sum(int(item.get("chunk_count") or 0) for item in reports)
    ready_count = sum(
        1 for item in reports
        if item.get("rag_status") in {"rag_ready", "indexed", "partial"}
        or item.get("rag_index_status") in {"indexed", "partial"}
    )
    rag_ready = ready_count > 0
    rag_document_count = sum(
        1 for item in reports
        if int(item.get("chunk_count") or 0) > 0
        or item.get("rag_status") in {"rag_ready", "indexed", "partial"}
        or item.get("rag_index_status") in {"indexed", "partial"}
    )
    summary = {
        "report_count": len(reports),
        "annual_count": annual_count,
        "chunk_count": chunk_count,
        "ready_count": ready_count,
        "rag_document_count": rag_document_count,
        "rag_status": "indexed" if rag_ready else ("pending" if reports else "empty"),
    }
    return {
        "report_status": state,
        "view_state": state,
        "summary": summary,
        "report_count": summary["report_count"],
        "annual_count": summary["annual_count"],
        "chunk_count": summary["chunk_count"],
        "ready_count": summary["ready_count"],
        "rag_document_count": summary["rag_document_count"],
        "rag_status": summary["rag_status"],
        "errors": errors or [],
    }


def _ts_code(symbol: str) -> str:
    if "." in symbol:
        return symbol
    from app.services.security_entity_resolver import ts_code_for
    return ts_code_for("CN", symbol)


def _period_end(report: dict[str, Any]) -> str | None:
    year = report.get("report_year")
    report_type = report.get("report_type")
    if not year:
        return None
    suffix = {
        "annual": "12-31",
        "semi_annual": "06-30",
        "q1": "03-31",
        "q3": "09-30",
    }.get(report_type, "12-31")
    return f"{year}-{suffix}"


async def _persist_report_documents(db: AsyncSession, symbol: str, reports: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Persist discovered CNINFO reports and attach safe report_id values."""
    ts_code = _ts_code(symbol)
    persisted: list[dict[str, Any]] = []
    for report in reports:
        safe_report = dict(report)
        pdf_url = safe_report.get("pdf_url")
        if not pdf_url:
            persisted.append(safe_report)
            continue
        source_url = safe_report.get("source_url") or pdf_url
        result = await db.execute(
            select(ReportDocument).where(
                ReportDocument.ts_code == ts_code,
                ReportDocument.pdf_url == pdf_url,
            )
        )
        doc = result.scalars().first()
        if not doc:
            doc = ReportDocument(
                ts_code=ts_code,
                report_type=safe_report.get("report_type") or "annual",
                period_end=_period_end(safe_report),
                title=safe_report.get("title") or "",
                source_url=source_url,
                pdf_url=pdf_url,
                report_year=safe_report.get("report_year"),
                source=safe_report.get("source") or "cninfo",
                disclosure_date=safe_report.get("announcement_date") or safe_report.get("disclosure_date"),
                confidence=safe_report.get("confidence"),
                download_status=safe_report.get("download_status") or "discovered",
                parse_status=safe_report.get("parse_status") or "pending",
            )
            db.add(doc)
            await db.flush()
        else:
            doc.report_type = safe_report.get("report_type") or doc.report_type
            doc.period_end = _period_end(safe_report) or doc.period_end
            doc.title = safe_report.get("title") or doc.title
            doc.report_year = safe_report.get("report_year") or doc.report_year
            doc.disclosure_date = safe_report.get("announcement_date") or safe_report.get("disclosure_date") or doc.disclosure_date
            doc.source = safe_report.get("source") or doc.source
            doc.confidence = safe_report.get("confidence") or doc.confidence
            if source_url and not doc.source_url:
                doc.source_url = source_url
            if pdf_url and not doc.pdf_url:
                doc.pdf_url = pdf_url
        safe_report["id"] = doc.id
        safe_report["report_id"] = doc.id
        safe_report["download_status"] = doc.download_status
        safe_report["parse_status"] = doc.parse_status
        safe_report["pdf_status"] = doc.download_status
        safe_report.update(_report_view_state(symbol, safe_report))
        safe_report["qa_ready"] = bool(doc.parsed and doc.parse_status in {"parsed", "partial"})
        safe_report["fusion_ready"] = bool(doc.rag_status in {"indexed", "partial"})
        safe_report["rag_index_status"] = doc.rag_status
        persisted.append({k: v for k, v in safe_report.items() if k not in {"local_path", "path"}})
    await db.commit()
    return persisted


async def _list_persisted_report_documents(db: AsyncSession, symbol: str, *, report_type: str = "annual") -> list[dict[str, Any]]:
    from app.services.report_fact_publication import official_report_url

    ts_code = _ts_code(symbol)
    stmt = select(ReportDocument).where(ReportDocument.ts_code == ts_code)
    if report_type not in ("all", "", None):
        stmt = stmt.where(ReportDocument.report_type == report_type)
    stmt = stmt.order_by(ReportDocument.period_end.desc().nullslast(), ReportDocument.report_year.desc().nullslast(), ReportDocument.id.desc())
    result = await db.execute(stmt)
    docs = result.scalars().all()
    out: list[dict[str, Any]] = []
    for doc in docs:
        if doc.pdf_url and official_report_url(doc.pdf_url) is None:
            continue
        classification = classify_report_document(doc.title, report_type=doc.report_type, category=doc.source)
        if classification.report_document_kind not in {KIND_ANNUAL_FULL, KIND_SEMI_ANNUAL_FULL, KIND_QUARTERLY}:
            continue
        if report_type == "annual" and classification.report_document_kind != KIND_ANNUAL_FULL:
            continue
        item = {
            "id": doc.id,
            "report_id": doc.id,
            "symbol": symbol,
            "ts_code": doc.ts_code,
            "report_type": doc.report_type,
            "period_end": doc.period_end,
            "title": doc.title,
            "source_url": doc.source_url,
            "pdf_url": doc.pdf_url,
            "report_year": doc.report_year,
            "source": doc.source,
            "disclosure_date": doc.disclosure_date,
            "announcement_date": doc.disclosure_date,
            "confidence": doc.confidence,
            "download_status": doc.download_status,
            "parse_status": doc.parse_status,
            "pdf_status": doc.download_status,
            "chunk_count": doc.chunk_count or 0,
            "rag_index_status": doc.rag_status,
            "rag_status": "rag_ready" if doc.rag_status in {"indexed", "partial"} else doc.rag_status,
            "qa_ready": bool(doc.parsed and doc.parse_status in {"parsed", "partial"}),
            "fusion_ready": bool(doc.rag_status in {"indexed", "partial"}),
        }
        item.update(classification.to_dict())
        if classification.report_year and not item.get("report_year"):
            item["report_year"] = classification.report_year
        item.update(_report_view_state(symbol, item))
        out.append(item)
    return out


@router.post("/{market}/{symbol}/reports/manual")
async def add_manual_report(
    market: str = Path(...),
    symbol: str = Path(...),
    body: ManualReportBody = Body(...),
    user: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    """
    手动录入 PDF URL（兜底入口）。

    安全校验：
    - URL host 必须在白名单内
    - URL 必须是 PDF
    - URL 必须 https 或 static.cninfo.com.cn（允许 http）
    - 不允许 file:// 或内网地址
    - 不泄露 local_path
    """
    valid, reason = _validate_manual_pdf_url(body.pdf_url)
    if not valid:
        return _json({
            "ok": False,
            "error_code": "INVALID_PDF_URL",
            "message": f"PDF URL rejected: {reason}",
        }, 400)
    # Store to DB if available
    period_end = f"{body.report_year}-12-31" if body.report_year else None
    record = {
        "symbol": symbol,
        "ts_code": _ts_code(symbol),
        "market": market.upper(),
        "report_year": body.report_year or 0,
        "report_type": "annual",
        "period_end": period_end,
        "title": body.title or f"{symbol} 年报 PDF",
        "announcement_date": body.announcement_date or "",
        "pdf_url": body.pdf_url,
        "source_url": body.pdf_url,
        "source": "manual",
        "source_host": (urlparse(body.pdf_url).hostname or ""),
        "confidence": 0.80,
        "discovery_method": "manual",
        "is_summary": False,
        "is_correction": False,
    }
    doc = None
    try:
        result = await db.execute(
            select(ReportDocument).where(
                ReportDocument.ts_code == record["ts_code"],
                ReportDocument.pdf_url == body.pdf_url,
            )
        )
        doc = result.scalars().first()
        if not doc:
            doc = ReportDocument(
                ts_code=record["ts_code"],
                report_type="annual",
                period_end=period_end,
                title=record["title"],
                source_url=body.pdf_url,
                pdf_url=body.pdf_url,
                report_year=body.report_year,
                source="manual",
                disclosure_date=body.announcement_date or None,
                confidence=0.80,
                download_status="discovered",
                parse_status="pending",
                rag_status="pending",
            )
            db.add(doc)
            await db.flush()
        await db.commit()
        record["id"] = doc.id
        record["report_id"] = doc.id
        record["download_status"] = doc.download_status
        record["parse_status"] = doc.parse_status
        record["rag_status"] = doc.rag_status
        record["pdf_status"] = doc.download_status
    except Exception as exc:
        await db.rollback()
        return _json({"ok": False, "error_code": "REPORT_MANUAL_SAVE_FAILED", "message": str(exc)[:300]}, 200)
    await _invalidate_company_v2_caches(market, symbol)
    return _json({"ok": True, "record": record, "message": "官方 PDF 链接已保存"})


@router.post("/{market}/{symbol}/reports/{report_id}/download")
async def download_company_v2_report_pdf(
    market: str = Path(...),
    symbol: str = Path(...),
    report_id: int = Path(...),
    user: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    if not settings.enable_company_v2_debug_api or not _is_dev_or_admin(user):
        return _json({"ok": False, "error_code": "AUTH_REQUIRED"}, 403)
    try:
        from app.services.company_v2_report_pdf_service import company_v2_report_pdf_service
        result = await company_v2_report_pdf_service.download_report(report_id, db)
        await _invalidate_company_v2_caches(market, symbol)
        return _json(_strip_sensitive_report_payload(result))
    except Exception as exc:
        return _json({"ok": False, "status": "download_failed", "error_code": "PDF_DOWNLOAD_FAILED", "message": str(exc)[:500]}, 200)


@router.post("/{market}/{symbol}/reports/{report_id}/parse")
async def parse_company_v2_report_pdf(
    market: str = Path(...),
    symbol: str = Path(...),
    report_id: int = Path(...),
    user: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    if not settings.enable_company_v2_debug_api or not _is_dev_or_admin(user):
        return _json({"ok": False, "error_code": "AUTH_REQUIRED"}, 403)
    try:
        from app.services.company_v2_pdf_text_parser import company_v2_pdf_text_parser
        result = await company_v2_pdf_text_parser.parse_report(report_id, db)
        await _invalidate_company_v2_caches(market, symbol)
        return _json(_strip_sensitive_report_payload(result))
    except Exception as exc:
        return _json({"ok": False, "status": "parse_failed", "error_code": "PDF_PARSE_FAILED", "message": str(exc)[:500]}, 200)


@router.post("/{market}/{symbol}/reports/{report_id}/verify")
async def verify_company_v2_report_pdf(
    market: str = Path(...),
    symbol: str = Path(...),
    report_id: int = Path(...),
    user: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    if not settings.enable_company_v2_debug_api or not _is_dev_or_admin(user):
        return _json({"ok": False, "error_code": "AUTH_REQUIRED"}, 403)
    try:
        from app.services.company_v2_official_field_extractor import extract_official_fields
        from app.services.company_v2_official_verification_service import extract_structured_fields, verify_official_fields

        result = await db.execute(select(ReportDocument).where(ReportDocument.id == report_id))
        doc: ReportDocument | None = result.scalars().first()
        if not doc:
            return _json({"ok": False, "status": "unverified", "error_code": "REPORT_NOT_FOUND", "report_id": report_id}, 200)
        if not doc.text_excerpt:
            return _json({"ok": False, "status": "unverified", "error_code": "REPORT_NOT_PARSED", "report_id": report_id}, 200)

        parsed_source: Any = doc.text_excerpt
        if doc.local_path:
            sidecar = FsPath(doc.local_path).with_suffix(".pages.json")
            if sidecar.exists():
                try:
                    parsed_source = json.loads(sidecar.read_text(encoding="utf-8"))
                except Exception:
                    parsed_source = doc.text_excerpt
        official = extract_official_fields(parsed_source, report_id=report_id)
        debug_data = await company_v2_debug_service.build_full(
            market, symbol,
            include_raw=False,
            providers=None,
            force_refresh=False,
            max_raw_chars=5000,
            db=db,
            history=True,
            period="annual",
            start_year=doc.report_year,
            end_year=doc.report_year,
        )
        structured = extract_structured_fields(
            debug_data,
            report_year=doc.report_year,
            report_type=doc.report_type,
            annual_required=doc.report_type == "annual",
        )
        verification = verify_official_fields(
            structured,
            official.get("official_fields") or {},
            report_year=doc.report_year,
            report_type=doc.report_type,
        )
        payload = {
            "ok": True,
            "report_id": report_id,
            "report_year": doc.report_year,
            "report_type": doc.report_type,
            "period": "annual" if doc.report_type == "annual" else None,
            "official_fields": official.get("official_fields") or {},
            "official_verification": verification,
        }
        _REPORT_VERIFICATION_CACHE[report_id] = payload
        doc.download_status = "verified" if verification.get("verified_fields_count", 0) else doc.download_status
        await db.commit()
        return _json(payload)
    except Exception as exc:
        return _json({"ok": False, "status": "unverified", "error_code": "OFFICIAL_VERIFICATION_FAILED", "message": str(exc)[:500]}, 200)


@router.post("/{market}/{symbol}/reports/{report_id}/ai-verify")
async def ai_verify_company_v2_report_pdf(
    market: str = Path(...),
    symbol: str = Path(...),
    report_id: int = Path(...),
    body: AIVerificationBody = Body(default_factory=AIVerificationBody),
    user: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    if not settings.enable_company_v2_debug_api or not _is_dev_or_admin(user):
        return _json({"ok": False, "error_code": "AUTH_REQUIRED"}, 403)
    request_id = str(uuid.uuid4())
    try:
        from app.services.company_v2_ai_official_verification_agent import verify_with_ai

        result = await db.execute(select(ReportDocument).where(ReportDocument.id == report_id))
        doc: ReportDocument | None = result.scalars().first()
        if not doc:
            return _json(build_ai_verify_error_payload(
                request_id=request_id,
                report_id=report_id,
                report_year=body.report_year,
                report_type=body.report_type,
                error_code="REPORT_NOT_FOUND",
                warnings=["report document unavailable"],
            ), 200)

        parsed_source: Any = None
        if doc.local_path:
            sidecar = FsPath(doc.local_path).with_suffix(".pages.json")
            if sidecar.exists():
                try:
                    parsed_source = json.loads(sidecar.read_text(encoding="utf-8"))
                except Exception:
                    parsed_source = None
        if parsed_source is None and doc.text_excerpt:
            parsed_source = {"text_pages": [{"page": 1, "text": doc.text_excerpt}]}
        if parsed_source is None:
            return _json(build_ai_verify_error_payload(
                request_id=request_id,
                report_id=report_id,
                report_year=body.report_year or doc.report_year,
                report_type=body.report_type or doc.report_type or "annual",
                error_code="REPORT_NOT_PARSED",
                warnings=["parsed PDF text/pages unavailable"],
            ), 200)

        report_year = body.report_year or doc.report_year
        report_type = body.report_type or doc.report_type or "annual"
        debug_data = await company_v2_debug_service.build_full(
            market, symbol,
            include_raw=False,
            providers=None,
            force_refresh=False,
            max_raw_chars=5000,
            db=db,
            history=True,
            period="annual" if report_type == "annual" else "all",
            start_year=report_year,
            end_year=report_year,
        )
        request_id = debug_data.get("request_id") or request_id
        from app.services.company_v2_official_verification_service import (
            ANNUAL_PERIOD_REQUIRED,
            STRUCTURED_ANNUAL_ROW_NOT_FOUND,
            extract_structured_fields,
        )
        structured_probe = extract_structured_fields(
            debug_data,
            report_year=int(report_year) if report_year else None,
            report_type=report_type,
            annual_required=report_type == "annual",
        )
        target_probe_fields = body.target_fields or ["revenue", "net_profit_parent", "net_profit", "operating_cashflow"]
        probe_entries = [structured_probe.get(field) for field in target_probe_fields if field in structured_probe]
        if probe_entries and all(isinstance(item, dict) and item.get("reason") in {STRUCTURED_ANNUAL_ROW_NOT_FOUND, ANNUAL_PERIOD_REQUIRED} for item in probe_entries):
            return _json(build_ai_verify_error_payload(
                request_id=request_id,
                report_id=report_id,
                report_year=report_year,
                report_type=report_type,
                error_code="STRUCTURED_ANNUAL_HISTORY_MISSING",
                warnings=["structured annual history unavailable for requested report year"],
            ), 200)
        structured_hash = hashlib.sha256(
            json.dumps(debug_data, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()[:16]
        file_hash = doc.file_sha256 or "nohash"
        cache_key = f"{report_id}:{file_hash}:{structured_hash}:{report_year}:{report_type}:{','.join(body.target_fields or [])}:{body.confidence_threshold}"
        if not body.force_refresh and cache_key in _REPORT_AI_VERIFICATION_CACHE:
            return _json(_REPORT_AI_VERIFICATION_CACHE[cache_key])

        report_document = {
            "report_id": report_id,
            "ts_code": doc.ts_code,
            "symbol": symbol,
            "report_year": report_year,
            "report_type": report_type,
            "pdf_url": doc.pdf_url,
            "source": doc.source or "cninfo",
        }
        ai_result = await asyncio.to_thread(
            verify_with_ai,
            report_document,
            parsed_source,
            debug_data,
            body.target_fields,
            int(report_year) if report_year else 0,
            report_type,
            confidence_threshold=body.confidence_threshold,
        )
        payload = {
            "ok": True,
            "report_id": report_id,
            "report_year": report_year,
            "report_type": report_type,
            "ai_verification_status": ai_result.get("verification_status"),
            "fields": ai_result.get("fields") or {},
            "human_review_queue": ai_result.get("human_review_queue") or [],
            "non_blocking_findings": ai_result.get("non_blocking_findings") or [],
            "summary_counts": ai_result.get("summary_counts") or {},
            "warnings": ai_result.get("warnings") or [],
            "request_id": request_id,
        }
        payload = sanitize_ai_verification_payload(payload)
        _REPORT_AI_VERIFICATION_CACHE[cache_key] = payload
        return _json(payload)
    except Exception as exc:
        return _json(build_ai_verify_error_payload(
            request_id=request_id,
            report_id=report_id,
            report_year=body.report_year,
            report_type=body.report_type,
            error_code="AI_VERIFICATION_FAILED",
            message=str(exc)[:500],
            warnings=["ai verification failed safely"],
        ), 200)


@router.get("/{market}/{symbol}/reports/{report_id}/verification")
async def get_company_v2_report_verification(
    market: str = Path(...),
    symbol: str = Path(...),
    report_id: int = Path(...),
    user: User | None = Depends(get_optional_user),
) -> JSONResponse:
    if not settings.enable_company_v2_debug_api or not _is_dev_or_admin(user):
        return _json({"ok": False, "error_code": "AUTH_REQUIRED"}, 403)
    cached = _REPORT_VERIFICATION_CACHE.get(report_id)
    if cached:
        return _json(cached)
    return _json({"ok": False, "report_id": report_id, "status": "unverified", "error_code": "VERIFICATION_NOT_FOUND"}, 200)


@router.get("/{market}/{symbol}/accuracy_audit")
async def accuracy_audit(
    market: str = Path(...),
    symbol: str = Path(...),
    user: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    """返回当前 CompanyV2 数据准确性审计报告。"""
    if not settings.enable_company_v2_debug_api or not _is_dev_or_admin(user):
        return _json({"ok": False, "error_code": "AUTH_REQUIRED"}, 403)
    try:
        from app.services.company_v2_accuracy_audit_service import audit_full_debug
        debug_data = await company_v2_debug_service.build_full(
            market, symbol,
            include_raw=False,
            providers=None,
            force_refresh=False,
            max_raw_chars=5000,
            db=db,
        )
        report_docs_module = debug_data.get("modules", {}).get("report_documents", {})
        row = (report_docs_module.get("normalized") or {}).get("rows", [{}])
        has_pdf = (row[0].get("documents_count") or 0) > 0 if row else False
        audit = audit_full_debug(debug_data, has_official_pdf=has_pdf)
        return _json({"ok": True, **audit})
    except Exception as exc:
        return _json({"ok": False, "error_code": "INTERNAL_ERROR", "message": str(exc)[:500]}, 200)


# ── Full-History Financial Dashboard Endpoints（Phase 6T-B） ──────────────────

@router.get("/{market}/{symbol}/history")
async def get_company_history(
    market: str = Path(...),
    symbol: str = Path(...),
    period: str = Query("quarterly", description="annual | quarterly | all"),
    start_year: int | None = Query(None, description="起始年份，默认从上市年份"),
    end_year: int | None = Query(None, description="截止年份，默认当前年"),
    force_refresh: bool = Query(False),
    user: User | None = Depends(get_optional_user),
) -> JSONResponse:
    """
    获取股票全历史财务仪表盘数据（上市以来全量）。

    返回所有财务模块的 history 序列，用于前端可视化。
    - period=annual: 仅年末数据
    - period=quarterly: 所有季度（默认）
    - period=all: 同 quarterly
    """
    if market.upper() != "CN":
        return _json({"ok": False, "error_code": "UNSUPPORTED_MARKET", "message": "Only CN market supported"})
    if period not in ("annual", "quarterly", "all"):
        period = "quarterly"
    try:
        from app.services.company_v2_history_service import build_company_history_dashboard
        data = await build_company_history_dashboard(
            market, symbol,
            period=period,
            start_year=start_year,
            end_year=end_year,
            force_refresh=force_refresh and user is not None,
        )
        return _json(_public_history_payload(data, market, symbol))
    except Exception:
        return _json({
            "ok": False,
            "market": market.upper(),
            "symbol": symbol,
            "modules": {},
            "module_status": {"available": 0, "total": 0},
            "source": [],
            "as_of": None,
            "coverage": {},
            "field_availability": {},
            "warnings": [],
            "reason_code": "DATA_NOT_AVAILABLE",
        }, 200)


@router.get("/{market}/{symbol}/history/module/{module_key}")
async def get_module_history(
    market: str = Path(...),
    symbol: str = Path(...),
    module_key: str = Path(...),
    period: str = Query("quarterly"),
    start_year: int | None = Query(None),
    end_year: int | None = Query(None),
    force_refresh: bool = Query(False),
    user: User | None = Depends(get_optional_user),
) -> JSONResponse:
    """
    获取单个财务模块的全历史数据（轻量接口）。
    """
    if not settings.enable_company_v2_debug_api or not _is_dev_or_admin(user):
        return _json({"ok": False, "error_code": "AUTH_REQUIRED"}, 403)
    valid_modules = {"profitability", "growth", "cashflow_quality", "solvency", "operation_capability", "dupont"}
    if module_key not in valid_modules:
        return _json({"ok": False, "error_code": "MODULE_NOT_FOUND", "message": f"Unknown: {module_key}"})
    try:
        from app.services.company_v2_history_service import get_module_history
        data = await get_module_history(
            market, symbol, module_key,
            period=period,
            start_year=start_year,
            end_year=end_year,
            force_refresh=force_refresh,
        )
        return _json(data)
    except Exception as exc:
        return _json({"ok": False, "error_code": "HISTORY_ERROR", "message": str(exc)[:500]}, 200)


@router.get("/{market}/{symbol}/stock_basic")
async def get_stock_basic(
    market: str = Path(...),
    symbol: str = Path(...),
    user: User | None = Depends(get_optional_user),
) -> JSONResponse:
    """
    获取股票/公司基本信息（含上市日期）。
    - list_date: 上市日期，用于确定历史数据起始年份
    - list_date_status: exact | seed | unknown
    """
    if not settings.enable_company_v2_debug_api or not _is_dev_or_admin(user):
        return _json({"ok": False, "error_code": "AUTH_REQUIRED"}, 403)
    try:
        from app.services.company_v2_stock_basic_service import get_stock_basic as _get_basic
        data = await _get_basic(symbol)
        return _json({"ok": True, **data})
    except Exception as exc:
        return _json({"ok": False, "error_code": "STOCK_BASIC_ERROR", "message": str(exc)[:500]}, 200)


@router.get("/{market}/{symbol}/profile")
async def get_company_profile(
    market: str = Path(...),
    symbol: str = Path(...),
    user: User | None = Depends(get_optional_user),
) -> JSONResponse:
    """Public page profile for Company V2 overview. Additive shape over stock_basic."""
    if market.upper() != "CN":
        return _json({"ok": True, "market": market.upper(), "symbol": symbol, "field_availability": {}})
    try:
        from app.services.company_v2_stock_basic_service import get_stock_basic as _get_basic
        data = await _get_basic(symbol)
        return _json({
            "ok": True,
            **data,
            "as_of_date": (data.get("source_metadata") or {}).get("as_of_date"),
            "observed_at": (data.get("source_metadata") or {}).get("observed_at"),
        })
    except Exception:
        return _json({
            "ok": False,
            "error_code": "PUBLIC_PROFILE_UNAVAILABLE",
            "message": "公司资料暂不可用，请稍后重试。",
        }, 200)


@router.get("/{market}/{symbol}/eod")
async def get_company_eod(
    market: str = Path(...),
    symbol: str = Path(...),
) -> JSONResponse:
    """Public, display-safe Tushare EOD modules; never a real-time quote."""
    from app.services.tushare_eod_gateway import tushare_eod_gateway

    try:
        data = await tushare_eod_gateway.get_company_snapshot(market, symbol)
    except Exception:
        data = {
            "ok": False, "market": market.upper(), "symbol": symbol,
            "fulfillment": "failed", "reason_code": "EOD_GATEWAY_INTERNAL_ERROR",
            "source": "tushare", "as_of": None, "freshness": "unavailable",
            "modules": {}, "field_availability": {}, "warnings": [],
            "fallback_providers_used": [],
        }
    return _json(_public_eod_payload(data, market, symbol))
