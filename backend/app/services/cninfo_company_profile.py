"""Bounded, exact-security company details from the existing official CNINFO source."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import logging
import re
import time

import httpx

from app.services.cninfo_announcement_sync import _request_json
from app.services.security_entity_resolver import ts_code_for

log = logging.getLogger(__name__)
_lock = asyncio.Lock()
_next_request = 0.0
_ENDPOINT = 'https://webapi.cninfo.com.cn/api/sysapi/p_sysapi1133'
_FIELDS = {'registered_address': 'F004V', 'office_address': 'F005V', 'main_business': 'F015V',
           'business_scope': 'F016V', 'introduction': 'F017V', 'website': 'F011V', 'chairman': 'F003V'}


def decode_profile(payload: dict, symbol: str, observed: datetime) -> dict | None:
    if type(payload.get('count')) is not int:
        raise ValueError('CNINFO_COMPANY_RESPONSE_INVALID')
    if payload.get('count') == 0:
        return None
    records = payload.get('records')
    if payload.get('count') != 1 or not isinstance(records, list) or len(records) != 1:
        raise ValueError('CNINFO_COMPANY_RESPONSE_INVALID')
    row = records[0]
    if (not isinstance(row, dict) or row.get('ASECCODE') != symbol
            or not isinstance(row.get('ORGNAME'), str) or not row['ORGNAME'].strip()):
        raise ValueError('CNINFO_COMPANY_IDENTITY_MISMATCH')
    if not all(key in row for key in ('F004V', 'F005V', 'F015V', 'F016V', 'F017V')):
        raise ValueError('CNINFO_COMPANY_SCHEMA_CHANGED')
    details = {field: value.strip() if isinstance(value := row.get(key), str) and value.strip() else None
               for field, key in _FIELDS.items()}
    return {'ts_code': ts_code_for('CN', symbol), 'source': 'cninfo_company_profile',
            'observed_at': observed.isoformat(), 'source_url': _ENDPOINT, 'fields': details}


def _headers() -> dict:
    # Reuse the already installed adapter's request signing material; no private key is stored.
    from akshare.stock.stock_profile_cninfo import _get_file_content_ths
    import py_mini_racer
    engine = py_mini_racer.MiniRacer()
    engine.eval(_get_file_content_ths('cninfo.js'))
    return {'Accept-Enckey': engine.call('getResCode1'), 'Origin': 'https://webapi.cninfo.com.cn',
            'Referer': 'https://webapi.cninfo.com.cn/', 'X-Requested-With': 'XMLHttpRequest'}


async def fetch_profile(symbol: str) -> dict | None:
    global _next_request
    if not re.fullmatch(r'\d{6}', symbol):
        raise ValueError('CNINFO_COMPANY_SYMBOL_INVALID')
    # One production worker, at most one supplement in flight; busy views retain the bulk snapshot.
    if _lock.locked() or time.monotonic() < _next_request:
        return None
    async with _lock:
        _next_request = time.monotonic() + 1.5
        try:
            async with asyncio.timeout(4):
                headers = await asyncio.to_thread(_headers)
                async with httpx.AsyncClient(headers=headers, timeout=3, follow_redirects=False) as client:
                    payload = await _request_json(client, 'POST', str(httpx.URL(_ENDPOINT, params={'scode': symbol})))
                return decode_profile(payload, symbol, datetime.now(timezone.utc))
        except Exception as exc:
            log.info('company_profile_supplement_unavailable symbol=%s error_class=%s', symbol, type(exc).__name__)
            return None


def supplement_profile(profile: dict, details: dict | None) -> dict:
    if not details or details.get('ts_code') != profile.get('ts_code') or details.get('source') != 'cninfo_company_profile':
        return profile
    try:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(details['observed_at'])
        if age < timedelta(minutes=-5) or age > timedelta(days=2):
            return profile
    except (ValueError, TypeError, KeyError):
        return profile
    result = {**profile, 'field_availability': dict(profile.get('field_availability') or {}),
              'source_metadata': dict(profile.get('source_metadata') or {})}
    field_sources = dict(result['source_metadata'].get('field_sources') or {})
    for key in _FIELDS:
        value = details.get('fields', {}).get(key)
        if isinstance(value, str) and value.strip():
            result[key] = value
            result['field_availability'][key] = True
            field_sources[key] = {'source': 'cninfo_company_profile', 'observed_at': details['observed_at']}
    result['source_metadata']['field_sources'] = field_sources
    result['source_metadata']['company_profile'] = 'cninfo_company_profile'
    result['source_metadata']['supplement_observed_at'] = details['observed_at']
    result['profile_source'] = 'cninfo_company_profile'
    return result
