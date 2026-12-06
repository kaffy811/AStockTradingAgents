"""Conservative publication boundary for unstructured model-generated numbers.

Legacy prose has no metric/entity/unit/evidence binding. A number occurring in
another field is not proof of a financial claim. Keep quantitative observations
in deterministically built tool data; route financial calculations to the
structured report pipeline. This module never treats model prose as evidence.
"""
from __future__ import annotations

import re
import unicodedata

_QUANTITY = re.compile(
    r"\d|百分之[零〇一二三四五六七八九十百千万亿两]+"
    r"|[零〇一二三四五六七八九十百千万亿两壹贰叁肆伍陆柒捌玖拾佰仟]+"
    r"(?:亿|万|元|倍|成|%|个百分点|年|季度|月|日)"
    r"|翻番|翻倍|减半|连续多年"
    r"|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|"
    r"forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|billion|"
    r"trillion|half|double|triple)\b", re.IGNORECASE,
)
_LIST_PREFIX = re.compile(r"^\s*(?:\d+[.)、]|[-*•])\s+")
_OMITTED = "相关数值缺少结构化证据绑定，已省略；请查看工具数据或财报原文。"


def guard_numeric_narrative(text: str) -> tuple[str, bool]:
    """Omit entire numeric clauses rather than replacing digits in place.

    Lists' ordinal markers are formatting, not evidence. Decimal points are not
    sentence separators. Tool data and citation metadata must not be passed as
    prose here: those are rendered separately by the caller.
    """
    output: list[str] = []
    rejected = False
    for line in text.splitlines():
        clauses = re.split(r"(?<=[。！？；;!?])", line)
        kept: list[str] = []
        for clause in clauses:
            candidate = unicodedata.normalize("NFKC", _LIST_PREFIX.sub("", clause))
            if _QUANTITY.search(candidate):
                rejected = True
                if not kept or kept[-1] != _OMITTED:
                    kept.append(_OMITTED)
            else:
                kept.append(clause)
        output.append("".join(kept))
    return "\n".join(output), rejected
