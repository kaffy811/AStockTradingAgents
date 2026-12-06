"""Cited amounts do not establish their causes, quality or assurance status.

These are rejection rules, not rewritten answers. Quotes are still untrusted
and must pass the original locator and report binding in the shared validator.
"""
from __future__ import annotations

import re
from collections.abc import Sequence

_CASH_PROFIT = re.compile(r"经营(?:活动)?(?:产生的)?(?:净)?现金|经营活动.*现金流量|经营性现金|经营现金流")
_PROFIT = re.compile(r"净利润|归母利润|归属于母公司.*利润")
_CAUSE = re.compile(r"主要源于|源于|源自|来自|由于|归因|归结于|得益于|缘于|主要原因|主要是|导致|造成|带来|体现出?.{0,60}影响|反映.{0,60}影响")
_MECHANISM = re.compile(r"折旧|摊销|营运资本|非付现|收付时点|结算周期|结算节拍|采购结算|存货.{0,12}占用")
_QUALITY = re.compile(
    r"(?:回款|现金转化|现金流|现金沉淀|产生现金流).{0,30}(?:稳固|稳健|稳定|优质|良好|持续|坚实)"
    r"|(?:持续|稳固|稳健|稳定|优质|良好|坚实).{0,25}(?:回款|产生现金流|现金转化)"
)
_NEGATION = re.compile(r"不能|不可|不应|无法|不足以|不代表|不等于|未能证明|没有证据|不得|需(?:要|进一步)?(?:评估|核验|观察|关注|验证)|尚需|仍需")
_REVIEW_ABSENCE = re.compile(
    r"(?:未|没有|无|尚无|并无|不存在|从未)(?:(?!审计|不等于|不代表|不能|披露|列示|说明|记载|提及)[^。；，,\n]){0,28}审阅(?:报告)?"
    r"|未经审计[和或及]审阅|审阅报告.{0,10}(?:未出具|不存在|尚无|没有)"
)
_SCOPE_CAUSE = re.compile(r"(?:归因|源于|导致|解释|包含|体现|反映).{0,45}(?:归母|合并|归属口径)|(?:归母|合并|归属口径).{0,45}(?:导致|造成|解释|原因)")
_TREND_DIFFERENCE = re.compile(r"背离|走势分化|走势相反|同比.{0,30}(?:分化|差异)|两者.{0,12}分化")
_EQUITY = re.compile(r"权益|资本")
_EQUITY_MOVEMENT = re.compile(r"(?:扣减|扣除|剔除).{0,25}(?:回购|股利|分红)|(?:回购|股利|分红).{0,20}(?:扣减|扣除|剔除)")
_CAPITAL_QUALITY = re.compile(r"资本缓冲(?:垫)?|(?:结构|资本|权益).{0,18}稳健|稳健.{0,18}(?:资本|权益|结构)")


def _asserted(clause: str, match: re.Match[str], kind: str) -> bool:
    """A later disclaimer cannot cancel an earlier positive assertion."""
    prefix = clause[:match.start()]
    # Negation stops at a contrast. "Cannot infer A but B happened" must
    # still validate B, including when a broad noun pattern spans the contrast.
    local = re.split(r'(?<!不)但(?:是)?|然而|不过|却', prefix + match.group())[-1]
    if _NEGATION.search(local):
        return False
    return not (kind == "hypothesis" and re.search(r"(?:若|如果|假设).{0,30}$", prefix))


def _source_asserts(pattern: re.Pattern[str], source: str) -> bool:
    # The source saying "unaudited does not mean unreviewed" is not evidence
    # that no review occurred. Conditional disclosure is not an actual event.
    return any(_asserted(clause, match, 'hypothesis')
               for clause in re.split(r'[。；;，,\n]', source)
               for match in pattern.finditer(clause))


def _mechanism_affirmed(mechanism: str, source: str) -> bool:
    """A reconciliation cause must not be a denied/conditional mechanism."""
    for clause in re.split(r'[。；;，,\n]|(?<!不)但(?:是)?|然而|不过|却', source):
        at = clause.find(mechanism)
        if at < 0:
            continue
        prefix = clause[:at]
        if not re.search(r'不能|不可|不应|无法|不足以|不代表|不等于|没有|并非|不是|未|若|如果|假设', prefix):
            return True
    return False


def cash_audit_errors(text: str, quotes: Sequence[str], *, kind: str) -> list[str]:
    """Reject unsupported specific explanations, preserving cautious comparisons."""
    sources = [re.sub(r"\s+", "", quote) for quote in quotes]
    has_cash_profit = bool(_CASH_PROFIT.search(text) and _PROFIT.search(text))
    errors: set[str] = set()
    for clause in re.split(r"[。；;，,\n]", text):
        review = _REVIEW_ABSENCE.search(clause)
        if review and _asserted(clause, review, kind) and not any(_source_asserts(_REVIEW_ABSENCE, q) for q in sources):
            errors.add("UNAUDITED_NOT_REVIEW_STATUS_PROOF")
        if not has_cash_profit:
            # Cash-quality assertions can also occur in the cash-flow chapter.
            cash_context = bool(_CASH_PROFIT.search(text))
        else:
            cash_context = True
        quality = _QUALITY.search(clause)
        if cash_context and quality and _asserted(clause, quality, kind) and not any(_source_asserts(_QUALITY, q) for q in sources):
            errors.add("CASH_AMOUNTS_NOT_COLLECTION_QUALITY_PROOF")
        movement = _EQUITY_MOVEMENT.search(clause)
        if (_EQUITY.search(text) and movement and _asserted(clause, movement, kind)
                and not any(re.search(r'所有者权益变动|本期增减变动|权益变动', q)
                            and re.search(r'回购|股利|分红', q) for q in sources)):
            errors.add('EQUITY_BALANCES_NOT_MOVEMENT_RECONCILIATION')
        capital = _CAPITAL_QUALITY.search(clause)
        if capital and _asserted(clause, capital, kind) and not any(_source_asserts(_CAPITAL_QUALITY, q) for q in sources):
            errors.add('CAPITAL_BALANCE_NOT_SOLVENCY_QUALITY_PROOF')
        if not has_cash_profit:
            continue
        cause = _CAUSE.search(clause)
        mechanisms = _MECHANISM.findall(clause)
        if cause and mechanisms and _asserted(clause, cause, kind):
            # A reconciliation or direct explanation must connect the named
            # mechanism to the actual cash/profit relationship. An isolated
            # depreciation/balance row does not establish that connection.
            if any(not any(_mechanism_affirmed(mechanism, q) and _CASH_PROFIT.search(q)
                           and (_PROFIT.search(q) or re.search(r"主要系|由于|所致|调节", q))
                           for q in sources) for mechanism in mechanisms):
                errors.add("CASH_PROFIT_CAUSE_NOT_DISCLOSED")
        scope = _SCOPE_CAUSE.search(clause)
        if scope and _TREND_DIFFERENCE.search(text) and _asserted(clause, scope, kind):
            if not any(_SCOPE_CAUSE.search(q) and _TREND_DIFFERENCE.search(q) for q in sources):
                errors.add("ATTRIBUTION_SCOPE_NOT_TREND_CAUSE")
    return sorted(errors)
