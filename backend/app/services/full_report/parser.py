"""Bounded native PDF evidence extraction for an isolated worker process."""
from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import signal
import sys
import unicodedata
from collections.abc import Iterator
from typing import Any

from pdfminer.high_level import extract_pages
from pdfminer.layout import LAParams, LTChar, LTContainer, LTImage, LTTextLine
from pypdf import PdfReader

from app.services.full_report.contracts import PARSER_VERSION
from app.services.full_report import native_rotation, source_quality
from app.services.report_pdf_storage import archive_verified_pdf, read_report_evidence_pdf

log = logging.getLogger(__name__)
_HEADING = re.compile(r"^(?:第[一二三四五六七八九十百0-9]+[节章]|[一二三四五六七八九十]+[、.])\s*\S")
_NUMERIC = re.compile(r"[0-9]|[—–-]")


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _walk(node: Any) -> Iterator[Any]:
    if isinstance(node, (LTTextLine, LTImage)):
        yield node
    elif isinstance(node, LTContainer):
        for child in node:
            yield from _walk(child)


def _bbox(box: tuple, width: float, height: float) -> list[float]:
    x0, y0, x1, y1 = box
    return [round(max(0, min(1, val)), 6) for val in (x0 / width, 1 - y1 / height, x1 / width, 1 - y0 / height)]


def _fragments(line: LTTextLine) -> list[dict]:
    """Keep actual glyph extents. Wide gaps split potential table cells."""
    result = []
    group: list[LTChar] = []
    for item in line:
        if not isinstance(item, LTChar) or not item.get_text().strip():
            continue
        if group and item.x0 - group[-1].x1 > max(3, item.size * 0.8):
            result.extend(_period_fragments(group))
            group = []
        group.append(item)
    if group:
        result.extend(_period_fragments(group))
    return result


def _period_fragments(chars: list[LTChar]) -> list[dict]:
    """Separate concatenated complete period captions at real glyph boundaries.

    Never split monetary strings by digit count or decimal places. A caption
    must consist entirely of two or more explicit year/period tokens.
    """
    text = "".join(char.get_text() for char in chars)
    tokens = list(re.finditer(r"20\d{2}年(?:半年度|度|\d{1,2}月\d{1,2}日|[147][-—–至－](?:3|6|9|12)月)?", text))
    if len(tokens) < 2 or "".join(token[0] for token in tokens) != text:
        return [_fragment(chars)]
    boundaries = {0: 0}
    length = 0
    for index, char in enumerate(chars, 1):
        length += len(char.get_text())
        boundaries[length] = index
    if any(token.start() not in boundaries or token.end() not in boundaries for token in tokens):
        return [_fragment(chars)]
    return [_fragment(chars[boundaries[token.start()]:boundaries[token.end()]]) for token in tokens]


def _fragment(chars: list[LTChar]) -> dict:
    return {
        "text": "".join(char.get_text() for char in chars),
        "bbox": (min(char.x0 for char in chars), min(char.y0 for char in chars),
                 max(char.x1 for char in chars), max(char.y1 for char in chars)),
    }


def _layout_page(layout: Any, page_number: int, *, include_all_rows: bool = False) -> tuple[list[dict], list[dict], list[dict]]:
    blocks, images, rows = [], [], []
    width, height = float(layout.width), float(layout.height)
    if width <= 0 or height <= 0:
        raise ValueError("PAGE_DIMENSIONS_INVALID")
    fragments = []
    for item in _walk(layout):
        if isinstance(item, LTImage):
            images.append({"bbox": _bbox(item.bbox, width, height)})
        else:
            text = item.get_text().strip()
            if text:
                blocks.append({"text": text, "bbox": _bbox(item.bbox, width, height)})
                fragments.extend(_fragments(item))
    blocks.sort(key=lambda block: (block["bbox"][1], block["bbox"][0]))
    for index, block in enumerate(blocks):
        block["block_id"] = f"p{page_number}-b{index + 1}"
    for fragment in sorted(fragments, key=lambda value: (-value["bbox"][3], value["bbox"][0])):
        if not rows or abs(rows[-1][0]["bbox"][3] - fragment["bbox"][3]) > 3:
            rows.append([])
        rows[-1].append(fragment)
    candidates = []
    for row_index, row in enumerate(rows, 1):
        row.sort(key=lambda value: value["bbox"][0])
        if not include_all_rows and (len(row) < 2 or not any(_NUMERIC.search(cell["text"]) for cell in row)):
            continue
        candidates.append({
            "row_id": f"p{page_number}-r{row_index}", "verification_status": "candidate",
            "header_path": [], "unit": None, "scope": "unknown",
            "cells": [{"cell_id": f"p{page_number}-r{row_index}-c{index}",
                       "column_index": index, "raw_text": cell["text"],
                       "bbox": _bbox(cell["bbox"], width, height)} for index, cell in enumerate(row, 1)],
        })
    return blocks, images, candidates


def _page_timeout(signum: int, frame: Any) -> None:
    raise TimeoutError("PAGE_PROCESSING_TIMEOUT")


def _bad_text_ratio(text: str) -> float:
    compact = re.sub(r"\s+", "", text)
    bad = text.count("\ufffd") + len(re.findall(r"\(cid:\d+\)", text))
    bad += sum(
        unicodedata.category(char).startswith("L") and not char.isascii()
        and not "\u3400" <= char <= "\u9fff" and not "\uf900" <= char <= "\ufaff"
        for char in compact
    )
    return bad / max(1, len(compact))


def _layout_text(blocks: list[dict], width: float, height: float) -> str:
    """Recover a faulty character map from the independent layout decoder.

    Position padding retains multi-column headers. This is native extraction,
    never an OCR guess or a substitution of a different report's text.
    """
    rows: list[list[dict]] = []
    for block in blocks:
        if not rows or abs(rows[-1][0]["bbox"][1] - block["bbox"][1]) * height > 3:
            rows.append([])
        rows[-1].append(block)
    output = []
    for row in rows:
        line = ""
        for block in sorted(row, key=lambda value: value["bbox"][0]):
            offset = round(block["bbox"][0] * width / 3.5)
            line += " " * max(2 if line else 0, offset - len(line)) + block["text"].strip()
        output.append(line)
    return "\n".join(output)


def _numeric_heading(block: dict) -> bool:
    """Known report headings near page top; never amount rows or footnotes."""
    bbox = block.get('bbox', [])
    return bool(len(bbox) == 4 and 0 <= bbox[1] <= .30 and re.fullmatch(
        r'\d{1,2}(?:\.\d{1,2}){0,2}\s+(?:重要提示|主要财务数据|本集团主要会计数据及财务指标|'
        r'股东信息|普通股股东情况|优先股股东情况|其他提醒事项|季度财务报表|财务报表)',
        block['text'].strip()))


def extract_full_report(content: bytes, *, max_pages: int = 1000, page_seconds: float = 8) -> dict:
    reader = PdfReader(io.BytesIO(content))
    count = len(reader.pages)
    if reader.is_encrypted or not count:
        raise ValueError("SOURCE_UNAVAILABLE")
    if count > max_pages:
        raise ValueError("RESOURCE_LIMIT")
    # Official PDFs can place their title/footer text in nested form figures.
    layouts = iter(extract_pages(io.BytesIO(content), laparams=LAParams(all_texts=True)))
    pages, sections, gaps = [], [], []
    section_stack: list[tuple[int, str]] = []
    current_section = "unclassified"
    layout_available = True
    total_chars = 0
    pdf_sha256 = hashlib.sha256(content).hexdigest()
    for number, pdf_page in enumerate(reader.pages, 1):
        page = {"physical_page": number, "printed_page": None, "parser_version": PARSER_VERSION,
                "rotation": int(pdf_page.rotation or 0), "width": float(pdf_page.mediabox.width),
                "height": float(pdf_page.mediabox.height), "blocks": [], "images": [], "table_rows": []}
        previous_alarm_handler = signal.signal(signal.SIGALRM, _page_timeout)
        try:
            signal.setitimer(signal.ITIMER_REAL, page_seconds)
            text = pdf_page.extract_text(extraction_mode="layout") or ""
            if len(text) > 200_000:
                raise ValueError("PAGE_TEXT_RESOURCE_LIMIT")
            page["text"] = text
            if layout_available:
                try:
                    layout = next(layouts)
                    page["blocks"], page["images"], page["table_rows"] = _layout_page(layout, number, include_all_rows=True)
                except Exception:
                    layout_available = False
                    gaps.append({"code": "LAYOUT_EXTRACTION_FAILED", "physical_page": number})
            page["text_extraction_method"] = "pypdf_layout"
            if _bad_text_ratio(text) > 0.02 and page["blocks"]:
                recovered = _layout_text(page["blocks"], page["width"], page["height"])
                if len(re.sub(r"\s+", "", recovered)) >= 60 and _bad_text_ratio(recovered) <= 0.02:
                    page["original_text_sha256"] = hashlib.sha256(text.encode()).hexdigest()
                    text = page["text"] = recovered
                    page["text_extraction_method"] = "pdfminer_layout_recovery"
            compact = re.sub(r"\s+", "", text)
            if not compact:
                # A page is blank only if its content stream is empty as well.
                stream = pdf_page.get_contents()
                page["quality_status"] = "ocr_required" if stream is not None and stream.get_data().strip() else "blank"
            elif _bad_text_ratio(text) > 0.02 or (len(compact) < 60 and any(
                (image["bbox"][2] - image["bbox"][0]) * (image["bbox"][3] - image["bbox"][1]) > 0.12
                for image in page["images"]
            )):
                page["quality_status"] = "ocr_required"
            elif not layout_available or any(
                (image["bbox"][2] - image["bbox"][0]) * (image["bbox"][3] - image["bbox"][1]) > 0.12
                for image in page["images"]
            ):
                page["quality_status"] = "layout_review_required"
            else:
                page["quality_status"] = "native_text"
            if source_quality.apply_profile(page, pdf_sha256,
                    _layout_text(page['blocks'], page['width'], page['height'])):
                text = page['text']
            elif layout_available and (page['quality_status'] not in {'native_text','blank'} or len(text)>16000):
                rotated = native_rotation.recover(layout, number)
                if rotated is not None:
                    page['original_native_text'] = text
                    page['original_text_sha256'] = hashlib.sha256(text.encode()).hexdigest()
                    page.update(rotated)
                    page['quality_status'] = 'native_layout_verified'
                    page['source_role'] = 'capital_instrument_terms'
                    page['text_extraction_method'] = native_rotation.ROTATION_VERSION
                    text = page['text']
            # An official cover is substantive identity/audit context, not blank.
            # Retain every byte/block; only assign its previously missing section.
            if (number == 1 and current_section == "unclassified"
                    and ((re.search(r"证券代码\s*[:：]\s*\d{6}", text)
                          and re.search(r"20\d{2}\s*年\s*(?:第[一二三四1234]季度|年度|半年度)报告", text))
                         or (page.get('source_role') == 'cover_identity' and source_quality.machine_ready(page,pdf_sha256)))):
                current_section = digest([number, "official_cover_identity_v1", page["text"]])
                sections.append({"section_id": current_section, "title": "报告标识与重要提示",
                                 "parent_section_id": None, "page_start": 1, "page_end": 1,
                                 "classification_status": "rule_classified"})
                page["section_classification_rule"] = "official_cover_identity_v1"
                section_stack.append((0, current_section))
            for block in page["blocks"]:
                if (_HEADING.match(block["text"]) or _numeric_heading(block)) and len(block["text"]) < 100 and not re.search(r"\.{3}|…|\s\d+$", block["text"]):
                    current_section = digest([number, block["block_id"], block["text"]])
                    depth = 1 if block["text"].startswith("第") else 2
                    while section_stack and section_stack[-1][0] >= depth:
                        section_stack.pop()
                    sections.append({"section_id": current_section, "title": block["text"],
                                     "parent_section_id": section_stack[-1][1] if section_stack else None,
                                     "page_start": number, "page_end": number, "classification_status": "candidate"})
                    section_stack.append((depth, current_section))
                block["section_id"] = current_section
                if sections:
                    sections[-1]["page_end"] = number
            if len(text) > 16000:
                gaps.append({"code": "FINANCIAL_CELL_REVIEW_REQUIRED", "physical_page": number})
        except Exception as exc:
            page["quality_status"] = "parse_failed"
            page.setdefault("text", "")
            gaps.append({"code": "PAGE_PROCESSING_FAILED", "physical_page": number,
                         "error_class": type(exc).__name__})
            layout_available = False
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous_alarm_handler)
        total_chars += len(page["text"])
        if total_chars > 20_000_000:
            raise ValueError("RESOURCE_LIMIT")
        page.update({
            "text_sha256": hashlib.sha256(page["text"].encode()).hexdigest(),
            "classification": "blank" if page["quality_status"] == "blank" else "substantive",
            "classification_reason": "empty_content_stream" if page["quality_status"] == "blank" else "all_nonblank_pages_retained",
            "section_id": current_section, "processing_status": "awaiting_analysis",
        })
        pages.append(page)
    try:
        native_rotation.validate_continuations(pages)
    except ValueError as exc:
        for page in pages:
            if page.get('native_geometry'):
                page['quality_status'] = 'layout_review_required'
                gaps.append({'code': str(exc), 'physical_page': page['physical_page']})
    for page in pages:
        if page['quality_status'] == 'native_layout_verified':
            page['source_validation'] = source_quality.seal(page, pdf_sha256,
                native_rotation.ROTATION_VERSION, source_quality.canonical(native_rotation.ROTATION_VERSION),
                'capital_instrument_terms')
        if not source_quality.machine_ready(page, pdf_sha256):
            gaps.append({'code': page['quality_status'].upper(), 'physical_page': page['physical_page']})
    return {"physical_pages": count, "pages": pages, "sections": sections, "gaps": gaps}


def report_identity(result: dict, context: dict) -> tuple[list[int], str]:
    """Bind code/unique issuer and a formal title in the same original.

    Some official covers contain only a logo and code. A short title/footer on
    the opening pages can supply the period, but prose mentioning old reports
    cannot override a contradictory formal title on the cover.
    """
    traditional = str.maketrans({"報": "报", "碼": "码", "銀": "银"})
    cover_text = unicodedata.normalize("NFKC", result["pages"][0]["text"]).translate(traditional)
    year_digits = str.maketrans("〇○零一二三四五六七八九", "000123456789")
    def normalize_title(text: str) -> str:
        compact = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text).translate(traditional))
        return re.sub(r"[二〇○零一三四五六七八九]{4}(?=年)", lambda match: match[0].translate(year_digits), compact)

    cover = normalize_title(cover_text)
    kinds = {"annual": "年度报告", "semi": "半年度报告", "q1": "(?:第一|一)季度报告", "q3": "(?:第三|三)季度报告"}
    expected_title = rf"{context['report_year']}年?{kinds[context['report_type']]}"
    title_pages = [page["physical_page"] for page in result["pages"][:20] if any(
        len(line.strip()) <= 150 and "。" not in line and _bad_text_ratio(line) <= 0.02
        and re.search(expected_title, normalize_title(line)) for line in page["text"].splitlines()
    )]
    cover_title = re.search(r"20\d{2}年?(?:半年度报告|年度报告|(?:第一|一|第三|三)季度报告)", cover)
    if cover_title and not re.fullmatch(expected_title, cover_title[0]):
        raise ValueError("REPORT_IDENTITY_MISMATCH")
    symbol = re.escape(context["ts_code"].split(".")[0])
    cover_codes = re.findall(r"(?:证券|股票|公司|A股)代码[:：]?(\d{6})(?!\d)", cover, re.I)
    if cover_codes and context["ts_code"].split(".")[0] not in cover_codes:
        raise ValueError("REPORT_IDENTITY_MISMATCH")
    identity_pages = [page["physical_page"] for page in result["pages"][:20] if re.search(
        rf"(?:证券|股票|公司|A\s*股)\s*代码\s*[:：]?\s*{symbol}(?!\d)",
        unicodedata.normalize("NFKC", page["text"]).translate(traditional), re.I,
    )]
    issuer_name = re.sub(r"\s+", "", context.get("issuer_name") or "").translate(traditional)
    exact_issuer = bool(issuer_name and context.get("issuer_name_source") and any(
        re.sub(r"(?:股份有限公司|有限责任公司|有限公司)$", "", re.sub(r"\s+", "", line)) == issuer_name
        for line in cover_text.splitlines()
    ))
    if not title_pages or not (identity_pages or exact_issuer):
        raise ValueError("REPORT_IDENTITY_MISMATCH")
    return sorted({1, *identity_pages, *title_pages}), "printed_security_code" if identity_pages else "exact_unique_registered_issuer"


def classify_verified_front_matter(result: dict, identity_pages: list[int], pdf_sha256: str) -> None:
    """Classify a bounded leading prefix only AFTER report identity is verified.

    This is structural ownership, not OCR/financial approval. Do not classify
    unknown body pages or an entirely unstructured document as front matter.
    Every page/block remains substantive and enters the frozen work packages.
    """
    pages = result['pages']
    prefix = []
    for page in pages:
        if page.get('section_id') != 'unclassified':
            break
        prefix.append(page)
    if (not prefix or len(prefix) >= len(pages) or len(prefix) > 20
            or not identity_pages or 1 not in identity_pages
            or any(not source_quality.machine_ready(p, pdf_sha256) for p in prefix)):
        return
    section = digest([PARSER_VERSION, pdf_sha256, 'verified_report_front_matter_v1',
                      identity_pages, [p['physical_page'] for p in prefix]])
    result['sections'].insert(0, {'section_id': section, 'title': '报告封面及前置材料',
        'parent_section_id': None, 'page_start': 1, 'page_end': prefix[-1]['physical_page'],
        'classification_status': 'rule_classified'})
    for page in prefix:
        page['section_id'] = section
        page['section_classification_rule'] = 'verified_report_front_matter_v1'
        page['section_identity_evidence_pages'] = list(identity_pages)
        for block in page['blocks']:
            block['section_id'] = section


def main() -> None:
    import resource

    resource.setrlimit(resource.RLIMIT_CPU, (240, 240))
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (2 * 1024**3, 2 * 1024**3))
    request = json.load(sys.stdin)
    content = read_report_evidence_pdf(request["report_id"], request["sha256"], registered_path=request["registered_path"])
    if content is None:
        raise ValueError("SOURCE_UNAVAILABLE")
    result = extract_full_report(content)
    identity_pages, identity_method = report_identity(result, request["context"])
    classify_verified_front_matter(result, identity_pages, request['sha256'])
    archive_verified_pdf(request["registered_path"], request["report_id"], request["sha256"], content)
    result["identity_evidence_pages"] = identity_pages
    result["identity_method"] = identity_method
    json.dump(result, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    try:
        main()
    except Exception as error:
        log.error("Full report parser failed error_class=%s", type(error).__name__)
        code = str(error) if isinstance(error, ValueError) and str(error) in {
            "SOURCE_UNAVAILABLE", "RESOURCE_LIMIT", "REPORT_IDENTITY_MISMATCH",
        } else "FULL_REPORT_PARSER_FAILED"
        json.dump({"error_code": code}, sys.stdout)
        raise SystemExit(1) from None
