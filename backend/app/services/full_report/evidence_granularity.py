"""An aggregate row cannot establish a more specific customer, asset or use."""
from __future__ import annotations

import re

_RULES = (
    (r'金融(?:业务|服务|监管|经营)?.{0,10}(?:牌照|资质)|(?:拥有|具备|取得).{0,12}金融牌照',
     r'金融.{0,12}(?:牌照|资质)|(?:金融许可证|金融业务许可)',
     'INCOME_ROWS_NOT_FINANCIAL_LICENSE_PROOF'),
    (r'由.{0,16}(?:传统|单一).{0,30}(?:拓展|转型|转变|演变)|从.{0,16}(?:传统|单一).{0,30}(?:拓展|转型|转变|演变)',
     r'(?:由|从).{0,16}(?:传统|单一).{0,30}(?:拓展|转型|转变|演变)|(?:历史转型|战略转型)',
     'CURRENT_BUSINESS_ROWS_NOT_HISTORICAL_TRANSITION_PROOF'),
    (r'(?:不同|各|分).{0,10}(?:客群|客户群|业务线|业务分部).{0,24}(?:回收|回款|分化|差异)',
     r'(?:客群|客户群|业务线|业务分部).{0,45}(?:回收|回款|应收|减值|坏账)|(?:回收|回款|应收|减值|坏账).{0,45}(?:客群|客户群|业务线|业务分部)',
     'AGGREGATE_RECOVERY_NOT_SEGMENT_PROOF'),
    (r'金融(?:投资)?资产.{0,18}(?:赎回|收回|到期|回笼|配置)|理财.{0,18}(?:赎回|资金运作|到期|回笼)|组合配置变动',
     r'(?:金融资产|理财|基金|金融投资).{0,35}(?:赎回|到期|回笼|收回.{0,10}现金)|(?:赎回|收回).{0,20}(?:金融资产|理财|基金|金融投资)',
     'AGGREGATE_INVESTMENT_NOT_ASSET_CLASS_PROOF'),
    (r'主动.{0,12}(?:优化|调整|管理|压降).{0,18}(?:债务|负债|融资)|优化.{0,12}(?:债务|负债|融资).{0,20}(?:存量|期限|结构)',
     r'(?:主动|优化|调整).{0,20}(?:债务|负债|融资).{0,20}(?:存量|期限|结构)|(?:债务|融资)管理策略',
     'DEBT_PAYMENT_NOT_MANAGEMENT_INTENT_PROOF'),
    (r'偿还到期(?:债务|借款|债券)|到期(?:债务|借款|债券).{0,12}偿还',
     r'到期.{0,12}(?:债务|借款|债券)|(?:债务|借款|债券).{0,12}到期',
     'DEBT_REPAYMENT_NOT_MATURITY_PROOF'),
    (r'(?:产能|生产规模|产业资本).{0,12}(?:扩建|扩张|扩充|扩大)|(?:扩建|扩张|扩充|扩大).{0,12}产能',
     r'(?:产能|生产线|工厂|生产规模).{0,20}(?:扩建|扩张|扩充|扩大)|(?:扩建|扩张|扩充|扩大).{0,20}(?:产能|生产线|工厂)',
     'CAPEX_NOT_CAPACITY_EXPANSION_PROOF'),
)


def _source_affirms(pattern: str, quote: str) -> bool:
    """A denied or conditional mention is not occurrence/intent evidence."""
    for clause in re.split(r'[。；;，,]|(?<!不)但(?:是)?|然而|不过|却', quote):
        for match in re.finditer(pattern, clause):
            local = clause[max(0, match.start()-24):match.end()+12]
            if not re.search(r'没有|未|并非|否认|不(?:会|再|是|代表|等于|应|得)|不能|若|如果|假设|拟|计划', local):
                return True
    return False


def granularity_errors(text: str, quotes: list[str], *, kind: str) -> list[str]:
    """Check positive assertions against the same continuous cited passage.

    A restriction written later cannot excuse an unsupported earlier assertion.
    Explicit conditional hypotheses and warnings are not facts of occurrence.
    """
    sources = [re.sub(r'\s+', '', quote) for quote in quotes]
    errors = set()
    for clause in re.split(r'[。；;，,]|(?<!不)但(?:是)?|然而|不过|却', text):
        for assertion, source, code in _RULES:
            for match in re.finditer(assertion, clause):
                prefix = clause[:match.start()]
                if re.search(r'不能.{0,30}(?:认定|推断|断言|证明|视为|等同|当作)|没有证据(?:证明|支持|表明)|不代表|不等于|并非', prefix):
                    continue
                if kind == 'hypothesis' and re.search(r'(?:若|如果|假设)(?:.{0,20}(?:用于|属于|确为).{0,10}|(?:未来|后续)?(?:出现|发生|确有|新增))?$', prefix):
                    continue
                if not any(_source_affirms(source, quote) for quote in sources):
                    errors.add(code)
    return sorted(errors)
