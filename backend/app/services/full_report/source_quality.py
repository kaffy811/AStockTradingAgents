"""Versioned source admission: an OCR label alone never makes a page readable."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

RECOVERY_REGISTRY = Path(__file__).with_name('page_recovery_registry.json')
SOURCE_QUALITY_VERSION = 'full-page-source-validation-v1'
RECOVERED_STATUSES = {'hybrid_text_verified', 'native_layout_verified'}


def canonical(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def registry() -> dict[str, Any]:
    raw = RECOVERY_REGISTRY.read_bytes()
    if len(raw) > 2_000_000:
        raise ValueError('SOURCE_RECOVERY_REGISTRY_TOO_LARGE')
    value = json.loads(raw)
    if value.get('version') != SOURCE_QUALITY_VERSION:
        raise ValueError('SOURCE_RECOVERY_REGISTRY_VERSION_MISMATCH')
    return value


def registry_sha() -> str:
    return hashlib.sha256(RECOVERY_REGISTRY.read_bytes()).hexdigest()


def profile(pdf_sha: str, page: int) -> dict[str, Any] | None:
    return next((p for p in registry()['pages'] if p['pdf_sha256']==pdf_sha and p['physical_page']==page), None)


def subject(page: dict[str, Any]) -> dict[str, Any]:
    # Section IDs are assigned after preparation. They do not change source text.
    return {'physical_page': page['physical_page'], 'text': page.get('text', ''),
            'blocks': [{k:b[k] for k in ('block_id','text','bbox') if k in b} for b in page.get('blocks', [])],
            'ocr_blocks': page.get('ocr_blocks', []), 'native_geometry': page.get('native_geometry'),
            'capital_instrument_table': page.get('capital_instrument_table')}


def seal(page: dict[str, Any], pdf_sha: str, method: str, authority_sha: str, role: str) -> dict[str, Any]:
    value = {'version': SOURCE_QUALITY_VERSION, 'pdf_sha256': pdf_sha,
             'physical_page': page['physical_page'], 'method': method, 'authority_sha256': authority_sha,
             'source_role': role, 'text_sha256': hashlib.sha256(page.get('text', '').encode()).hexdigest(),
             'content_sha256': canonical(subject(page)), 'financial_fact_admission': False,
             'human_review_status': 'not_performed'}
    return {**value, 'validation_sha256': canonical(value)}


def machine_ready(page: dict[str, Any], pdf_sha: str | None = None) -> bool:
    quality = page.get('quality_status')
    if quality in {'native_text', 'blank'}:
        return not (page.get('source_validation') or page.get('ocr_blocks') or page.get('native_geometry'))
    proof = page.get('source_validation') or {}
    if (quality not in RECOVERED_STATUSES or proof.get('version') != SOURCE_QUALITY_VERSION
            or proof.get('physical_page') != page.get('physical_page')
            or proof.get('financial_fact_admission') is not False
            or proof.get('human_review_status') != 'not_performed'
            or not re.fullmatch(r'[a-f0-9]{64}', str(proof.get('pdf_sha256', '')))
            or (pdf_sha is not None and proof.get('pdf_sha256') != pdf_sha)
            or canonical({k:v for k,v in proof.items() if k != 'validation_sha256'}) != proof.get('validation_sha256')):
        return False
    if proof.get('text_sha256') != page.get('text_sha256', proof.get('text_sha256')):
        return False
    if 'blocks' in page and (canonical(subject(page)) != proof.get('content_sha256')
            or hashlib.sha256(page.get('text','').encode()).hexdigest() != proof.get('text_sha256')):
        return False
    if quality == 'hybrid_text_verified':
        selected = profile(proof['pdf_sha256'], page['physical_page'])
        return bool(selected and proof.get('method')=='fixed_original_native_ocr_recovery'
                    and proof.get('authority_sha256')==canonical(selected)
                    and proof.get('content_sha256')==selected['expected_content_sha256'])
    from app.services.full_report.native_rotation import ROTATION_VERSION
    valid = (proof.get('method')==ROTATION_VERSION and proof.get('authority_sha256')==canonical(ROTATION_VERSION)
             and proof.get('source_role')=='capital_instrument_terms')
    if valid and 'blocks' in page:
        from app.services.full_report.native_rotation import geometry_ready
        valid = geometry_ready(page)
    return valid


def financial_native(page: dict[str, Any]) -> bool:
    """OCR/capital-tool recovery cannot silently mint primary-statement facts."""
    return (page.get('quality_status')=='native_text' and machine_ready(page)
            and page.get('text_extraction_method') not in {'pdfminer_native_with_bound_ocr_verification', 'native-capital-tool-geometry-v1'})


def apply_profile(page: dict[str, Any], pdf_sha: str, native_text: str) -> bool:
    selected = profile(pdf_sha, page['physical_page'])
    if selected is None:
        return False
    blocks = [{k:b[k] for k in ('text','bbox') if k in b} for b in page.get('blocks', [])]
    if canonical(blocks) != selected.get('native_blocks_sha256'):
        raise ValueError('SOURCE_RECOVERY_NATIVE_BINDING_MISMATCH')
    page['original_native_text'] = page.get('text', '')
    page['original_text_sha256'] = hashlib.sha256(page['original_native_text'].encode()).hexdigest()
    page['text'] = native_text
    page['text_extraction_method'] = 'pdfminer_native_with_bound_ocr_verification'
    page['ocr_blocks'] = selected['verified_image_text']
    page['source_role'] = selected['source_role']
    if selected.get('native_and_visible_dates_are_separate'):
        page['source_notes'] = '原生文字层日期与可见封面月份分别保留，不合并、不代替正式披露时间。'
    page['source_validation'] = seal(page, pdf_sha, 'fixed_original_native_ocr_recovery', canonical(selected), selected['source_role'])
    page['quality_status'] = 'hybrid_text_verified'
    if not machine_ready(page, pdf_sha):
        raise ValueError('SOURCE_RECOVERY_CONTENT_BINDING_MISMATCH')
    return True


def semantic_errors(prose: str, evidence: list[dict[str, Any]], *, kind: str) -> list[str]:
    """A slogan is not performance proof; redemption options are not maturities."""
    from app.services.full_report.cash_audit_semantics import _asserted, _source_asserts
    roles={e.get('source_role','original_report_text') for e in evidence}
    errors=set()
    if roles=={'issuer_values_divider'} and (kind not in {'reported','issuer_explanation'}
            or not re.search(r'报告|自述|价值观|理念|目标|愿景|提出|宣称',prose)):
        errors.add('ISSUER_VALUE_STATEMENT_NOT_OPERATING_PROOF')
    if 'capital_instrument_terms' in roles:
        for clause in re.split(r'[。；;，,\n]',prose):
            maturity=re.compile(r'赎回.{0,12}(?:即|就是|等于|视作|作为|代表).{0,12}到期|(?:首次|首个).{0,8}赎回.{0,8}到期')
            exercise=re.compile(r'(?:已|已经|完成|全部).{0,5}赎回|(?:即将|将于|届时).{0,8}到期')
            if any(_asserted(clause,m,kind) for m in maturity.finditer(clause)):
                errors.add('REDEMPTION_OPTION_NOT_MATURITY_PROOF')
            if any(_asserted(clause,m,kind) for m in exercise.finditer(clause)):
                quotes=[re.sub(r'\s+','',e['quote']) for e in evidence]
                affirmed = re.compile(r'已(?:经)?赎回|完成赎回|到期日[:：]')
                if not any(_source_asserts(affirmed, q) and not re.search(r'未(?:经)?赎回|尚未赎回', q) for q in quotes):
                    errors.add('CAPITAL_TOOL_OPTION_NOT_EXERCISE_PROOF')
    return sorted(errors)
