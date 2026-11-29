"""Conserve native and positioned source streams, including redaction ranges.

Two PDF decoders are projections of one page, never independent economic proof.
The denominator is the archived page, not the segments that happened to exist.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Any

from app.services.full_report.parser import digest
from app.services.full_report.source_quality import machine_ready

SOURCE_COVERAGE_VERSION = "full-source-conservation-v2-native-ocr-geometry"
_CONTACTS = (
    ("email", re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")),
    ("phone", re.compile(r"(?i)(?:电话|传真|手机|联系电话|Tel|Fax)\s*[:：]?\s*[+()\d -]{7,}")),
    ("identifier", re.compile(r"(?:身份证(?:号码|号)?|证件号码|护照号码|银行账号|账户号码)\s*[:：]?\s*[A-Za-z\d -]{6,}")),
)


def compact(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def redacted(text: str) -> tuple[str, list[dict[str, Any]]]:
    matches = sorted((m.start(), m.end(), kind) for kind, pattern in _CONTACTS for m in pattern.finditer(text))
    parts, transformations, cursor, output = [], [], 0, 0
    for start, end, kind in matches:
        if start < cursor:
            continue
        prefix = text[cursor:start]
        parts += [prefix, "[联系方式已隐藏]"]
        output += len(prefix)
        transformations.append({"kind": kind, "source_start": start, "source_end": end,
                                "source_sha256": sha(text[start:end]), "output_start": output,
                                "output_end": output + len("[联系方式已隐藏]")})
        output += len("[联系方式已隐藏]")
        cursor = end
    return "".join(parts) + text[cursor:], transformations


def page_sources(page: dict[str, Any], max_chars: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    number = page["physical_page"]
    blocks = page.get("blocks", [])
    native = str(page.get("text", ""))
    positioned = "\n".join(b.get("text", "") for b in blocks)
    native_clean, _ = redacted(native)
    positioned_clean, _ = redacted(positioned)
    equivalent = bool(native.strip() and positioned.strip() and compact(native) == compact(positioned)
                      and compact(native_clean) == compact(positioned_clean))
    segments, streams, block_ranges, position = [], [], [], 0
    for block in blocks:
        value = block.get("text", "")
        block_ranges.append({"block_id": block["block_id"], "start": position, "end": position + len(value),
                             "source_sha256": sha(value), "bbox": block.get("bbox")})
        position += len(value) + 1
    sources = [("native", native), ("positioned", positioned)]
    if page.get('ocr_blocks'):
        sources.append(('ocr', '\n'.join(b['text'] for b in page['ocr_blocks'])))
    for channel, source in sources:
        clean, transformations = redacted(source)
        projection = "native" if channel == "positioned" and equivalent else channel
        refs = []
        if projection == channel:
            for offset in range(0, len(clean), max_chars):
                ref = f"p{number}:{channel}-text:{offset}"
                refs.append(ref)
                segments.append({"ref": ref, "page": number, "block_id": f"p{number}:{channel}-text",
                                 "offset": offset, "source_channel": channel, "source_end": min(offset + max_chars, len(clean)),
                                 "section_id": page.get("section_id"), "text": clean[offset:offset + max_chars],
                                 "source_role": page.get('source_role', 'original_report_text'),
                                 "source_notes": page.get('source_notes'),
                                 "source_validation_sha256": (page.get('source_validation') or {}).get('validation_sha256'),
                                 "economic_source_id": 'capital-tool-table:' + page['capital_instrument_table']['economic_source_group']
                                  if page.get('capital_instrument_table',{}).get('economic_source_group') else f"page:{number}:same-original"})
        streams.append({"channel": channel, "source_chars": len(source), "source_sha256": sha(source),
                        "redacted_chars": len(clean), "redacted_sha256": sha(clean),
                        "projection": projection, "refs": refs, "transformations": transformations,
                        "projection_reason": "NFKC_WHITESPACE_EQUIVALENCE" if projection != channel else "FULL_STREAM_RETAINED"})
    ledger = {"version": SOURCE_COVERAGE_VERSION, "page_artifact_sha256": digest(page),
              "physical_page": number, "streams": streams, "positioned_blocks": block_ranges,
              "quality_status": page.get('quality_status', 'unknown'),
              "visual_source_review": 'pending' if not machine_ready(page) else 'separate_professional_gate',
              "source_validation": page.get('source_validation'),
              "original_native_projection": {'sha256': sha(page['original_native_text']),
                 'chars': len(page['original_native_text']), 'transformation': page.get('text_extraction_method')}
                 if 'original_native_text' in page else None,
              "independent_economic_sources": 1, "all_source_content_accounted": True}
    return segments, ledger


def verify_source_coverage(bundle: dict[str, Any], pages: list[dict[str, Any]]) -> bool:
    actual = [s for u in bundle["units"] for s in u["segments"]]
    expected, ledgers = [], []
    for page in pages:
        spans, ledger = page_sources(page, 3500)
        expected.extend(spans)
        ledgers.append(ledger)
    return (bundle.get("source_coverage_version") == SOURCE_COVERAGE_VERSION
            and digest(actual) == digest(expected)
            and digest([p.get("source_coverage") for p in bundle["page_ledger"]]) == digest(ledgers))
