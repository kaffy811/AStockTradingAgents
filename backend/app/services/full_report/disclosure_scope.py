"""Literal, item-specific non-disclosure; a search miss never proves absence."""
from __future__ import annotations

import re
import unicodedata
from typing import Any

_SUBJECTS = {
    "research_detail": r"研发(?:费用|支出|投入)?(?:细分|明细|结构)?",
    "guarantees": r"担保(?:事项|明细|情况)?",
    "capacity": r"产能(?:利用率|利用|情况)?",
    "cash_reconciliation": r"利润.{0,8}现金|现金流量调节表|现金流量表补充资料",
    "receivables": r"应收(?:账款|款项).{0,8}(?:账龄|结构|明细)",
    "inventory": r"存货.{0,8}(?:跌价|减值|明细|参数)",
    "redemption": r"回售.{0,8}(?:条款|时间|期限|细则)",
}


def normalized(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).strip("。；;")


def absence_supported(text: str, citations: list[Any], refs: dict[str, Any], identity: dict[str, Any],
                      absence_pattern: re.Pattern[str]) -> bool:
    clauses = [part.strip() for part in re.split(r"[。；;\n]", text) if absence_pattern.search(part)]
    if not clauses:
        return True
    year = str(identity.get("report_year") or str(identity.get("period_end", ""))[:4])
    for clause in clauses:
        subjects = {key for key, pattern in _SUBJECTS.items() if re.search(pattern, clause)}
        if not subjects:
            return False
        matched = False
        for citation in citations:
            ref, quote = citation.ref, citation.quote
            source = refs.get(ref, {}).get("text", "")
            if not source or normalized(quote) not in normalized(source):
                continue
            quote_subjects = {key for key, pattern in _SUBJECTS.items() if re.search(pattern, quote)}
            # The entire negated clause, including granularity/qualifiers, must
            # be in this original quote; a shared word or another item is not enough.
            if subjects != quote_subjects or normalized(clause) not in normalized(quote):
                continue
            if re.search(r"上年|上期|以前年度|前期", quote) and not re.search(r"上年|上期|以前年度|前期", clause):
                continue
            if any(y != year for y in re.findall(r"20\d{2}", quote)):
                continue
            matched = True
            break
        if not matched:
            return False
    return True


def dividend_plan(text: str) -> bool:
    return bool(re.search(r"(?:计划|拟|预案|方案|不派发|不分配).{0,25}(?:现金红利|现金股利|现金分红)|利润分配(?:计划|预案|方案)", text))


def dividend_payment(text: str) -> bool:
    return bool(re.search(r"已(?:经)?(?:实际)?支付|实际支付|已派发|已付|本期未支付|报告期未支付", text)) or current_dividend_payment(text)


def current_dividend_payment(text: str) -> bool:
    for sentence in re.split(r'[。；;\n]',text):
        if (re.search(r'(?:本报告期|本期|报告期内|期内).{0,24}(?:支付|派发)',sentence)
                and not re.search(r'(?:本报告期|本期|报告期内|期内).{0,12}(?:计划|拟|预案)',sentence)):
            return True
    return False


def invalid_payment_inference(text: str, quotes: str) -> bool:
    for clause in re.split(r'[。；;，,\n]',text):
        if not re.search(r'股利|现金红利|现金分红',clause):
            continue
        payment_word=re.search(r'未支付|已(?:经)?(?:实际)?支付|实际支付|已派发|已付|支付为零',clause)
        caution=re.search(r'不能(?:将|把|推断|认定|证明)|不代表|不等于|不等同|不可据',clause)
        if caution and payment_word and caution.start()<payment_word.start():
            continue
        negative = bool(re.search(r'未支付|没有支付|支付为零|无.{0,6}现金分红支出',clause))
        if not negative and not dividend_payment(clause):
            continue
        requires_current = bool(re.search(r'本期|当期|报告期|期内',clause))
        if not (current_dividend_payment(quotes) if requires_current else dividend_payment(quotes)):
            return True
        if negative and not re.search(r'未支付|没有支付|无.{0,6}现金分红支出',quotes):
            return True
        if not negative:
            positive_sources=[s for s in re.split(r'[。；;，,\n]',quotes)
                if re.search(r'股利|现金红利|现金分红',s) and dividend_payment(s)
                and not re.search(r'未支付|没有支付|支付为零|无.{0,6}现金分红支出',s)
                and (not requires_current or current_dividend_payment(s))]
            if not positive_sources:
                return True
    return False
