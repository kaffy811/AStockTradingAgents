"""Conservative checks anchored to the report's explicit statement layout."""
from __future__ import annotations

import re
from collections.abc import Iterable

_LOSS = re.compile(r"(?:信用|资产)减值(?:损失|准备)|存货跌价(?:计提|准备)|(?:应收款|应收账款)?坏账计提")
_GROSS_EFFECT = re.compile(r"(?:侵蚀|冲减|减少|降低|压低|拖累|计入|影响)[^。；;]{0,24}毛利")
_CAUTION = re.compile(r"不能|不可|不应|并非|而非|不是|不直接|不等于")


def impairment_gross_profit_mismatch(text: str, sources: Iterable[str]) -> bool:
    """Reject a specific misclassification, never infer a missing table layout.

    This is deliberately limited to an income statement explicitly listing the
    impairment loss after total operating costs and before operating profit.
    It does not classify an inventory write-down as a gross-profit error merely
    because the issuer mentions inventory, and it does not rewrite rejected text.
    """
    source = "\n".join(sources)
    separate_loss = re.search(
        r"营业总成本[\s\S]*?\n\s*(?:信用|资产)减值损失[^\n]*\n[\s\S]*?营业利润",
        source,
    )
    if separate_loss is None:
        return False
    for sentence in re.split(r"[。；;\n]", text):
        loss = _LOSS.search(sentence)
        effect = _GROSS_EFFECT.search(sentence)
        if loss is None or effect is None or loss.start() > effect.start():
            continue
        # Negated/cautionary statements require semantic review, not this rule.
        if _CAUTION.search(sentence[:effect.end()]):
            continue
        return True
    return False


def impairment_presentation_scope(text: str, sources: Iterable[str]) -> bool:
    """A narrow source-bound statement classification, not a valuation opinion."""
    if not all(word in text for word in ('资产减值损失', '信用减值损失', '营业利润')):
        return False
    if not re.search(r'列示|列报|独立|营业总成本之后', text):
        return False
    return any(re.search(r'合并(?:及公司)?利润表[\s\S]*?营业总成本[\s\S]*?资产减值损失'
                         r'[\s\S]*?信用减值损失[\s\S]*?营业利润', source)
               for source in sources)
