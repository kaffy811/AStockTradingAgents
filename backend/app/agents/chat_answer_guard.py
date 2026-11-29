"""Reject unsafe recommendation sentences; never disguise them with synonyms.

This deterministic backstop complements grounded numeric validation. It is not
a claim to have solved semantic financial-safety classification in all cases.
"""
import re

REFUSAL = '本次生成包含不适合直接提供的交易结论，已停止展示。可以改为核对客观财务指标、行情来源和风险条件。'
ACTION_WORDS = frozenset({'买入', '卖出', '做多', '做空', '抄底', '目标价', '稳赚', '必涨', '追涨', '下单'})
_RECOMMENDATION = re.compile(r'(?:建议|推荐|应该|适合|值得|务必|立刻|马上|赶紧|继续|可以)(?:你|您|投资者)?(?:现在|立即|马上)?(?:买入|卖出|加仓|减仓|做多|做空|抄底|追涨)|稳赚|必涨|保证.{0,5}(?:收益|盈利)|目标价\s*(?:为|是|约|[:：])?\s*\d|\b(?:you should|recommend(?:ed)?(?: you)?)\s+(?:buy|sell)|guaranteed\s+(?:return|profit)', re.I)


def guard_generated_research(text: str) -> str:
    for match in _RECOMMENDATION.finditer(text):
        prefix = text[max(0, match.start()-12):match.start()]
        # "不建议买入" / "不能保证收益" are transparent limitations. An
        # unrelated "不要犹豫" does not authorize the next recommendation.
        if re.search(r'(?:不|不能|不会|无法|不应|不得)$', prefix) and not prefix.endswith('不得不'):
            continue
        return REFUSAL
    return text
