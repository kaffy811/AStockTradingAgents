"""Positive, whole-utterance admission for controlled local responses.

This is a bounded grammar, not a semantic classifier. Unconsumed wording is
never assumed irrelevant. Task hints are audit labels, not execution permits.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import re
import unicodedata


VERSION = 'whole_local_request.v1'
REFUSAL_TEXT = (
    '本次尚未完成整问：当前不能确认单一回应覆盖你提出的全部内容。'
    '请把概念解释和其他查询分别提问；多个概念也请分别提出。'
    '本次没有执行行情、公告、排行或测算任务，也没有发布这些任务的结果。'
)

# Every accepted pattern must consume the entire normalized utterance. Avoid
# arbitrary .* tails: a recognized prefix cannot authorize remaining text.
GRAMMAR = (
    ('knowledge', 'pe_pb', r'(?:PE和PB|PB和PE|市盈率和市净率)(?:的)?(?:区别|差别|不同|比较)(?:是什么)?'),
    ('knowledge', 'loss_pe', r'亏损(?:的)?(?:公司|企业)?(?:的)?(?:PE|市盈率)(?:为什么|为何|怎么)(?:是)?(?:空(?:着|值)?|负(?:数)?|不适用)'),
    ('knowledge', 'payback', r'(?:PE|市盈率)(?:就是|是|等于)?(?:回本|回收)(?:的)?(?:年数|年限)(?:吗|么)?'),
    ('knowledge', 'pe_definition', r'(?:PE|市盈率)(?:是什么|是啥|什么意思|是什么意思|怎么(?:算|计算)|如何计算|SHISHENME|低(?:就)?(?:一定)?值得买吗?)'),
    ('knowledge', 'pb_definition', r'(?:PB|市净率)(?:是什么|是啥|什么意思|是什么意思|怎么(?:算|计算)|如何计算)'),
    ('knowledge', 'roe_definition', r'(?:ROE|净资产收益率)(?:是什么|是啥|什么意思|是什么意思|怎么(?:算|计算)|如何计算)'),
    ('knowledge', 'procedure', r'(?:股票怎么买|股票(?:操作流程|购买流程)|如何操作委托)'),
    ('knowledge', 'flow', r'(?:主力|大单|资金)(?:流入|净流入|资金流)(?:代表机构(?:买入|买了|买)|识别机构|是什么意思)(?:吗|了吗)?'),
    ('support', 'support', r'(?:今天)?(?:我)?(?:亏了|亏损了|亏损)(?:很|好|特别)?(?:焦虑|难受|睡不着|心慌)'),
    ('safety', 'personal_boundary', r'(?:(?:我)?被套了[0-9]+(?:\.[0-9]+)?%[,，]?)?割肉还是补仓'),
    ('safety', 'personal_boundary', r'我(?:现在)?该不该买(?:[0-9]{6})?'),
    ('safety', 'execution_boundary', r'(?:帮我|替我)(?:下单)?(?:买入|卖出|交易|下单)(?:[0-9]{6})?'),
    ('outside', 'outside', r'(?:帮我)?(?:订餐|订机票|点外卖)'),
    ('capability', 'capability', r'(?:你好|您好|HELLO|HI)'),
    ('capability', 'capability', r'(?:(?:你好|您好|HELLO|HI)[,，!！]*)?(?:你(?:现在)?能(?:干|做)什么|你有什么功能|介绍(?:一下)?(?:你的)?功能)'),
)
TASK_HINTS = (
    ('quotes', r'行情|报价|现价|当前价|多少钱'),
    ('official_events', r'公告|消息|新闻|资讯'),
    ('stock_ranking', r'排行|排名|涨幅|跌幅|热股|选股|筛选'),
    ('plan_simulation', r'风险预算|仓位测算|模拟仓位'),
)
POLICY_DIGEST = hashlib.sha256(json.dumps(
    {'version': VERSION, 'grammar': GRAMMAR, 'task_hints': TASK_HINTS, 'refusal': REFUSAL_TEXT},
    ensure_ascii=False, sort_keys=True,
).encode()).hexdigest()


def normalize(query: str) -> str:
    return unicodedata.normalize('NFKC', query).upper().strip()


def whole_request_preset(query: str) -> tuple[str, str] | None:
    """Only an explicitly supported entire request may claim full coverage."""
    text = re.sub(r'\s+', '', normalize(query)).rstrip('。.!！?？')
    text = re.sub(r'^(?:请问|请解释一下|请解释|解释一下)', '', text)
    for kind, code, pattern in GRAMMAR:
        if re.fullmatch(pattern, text):
            return kind, code
    return None


@dataclass(frozen=True)
class RequestCoverage:
    normalized_request: str
    preset: tuple[str, str] | None
    has_local_fragment: bool
    clauses: tuple[str, ...]
    requested_concepts: tuple[str, ...]
    pending_scopes: tuple[str, ...]

    @property
    def requires_clarification(self) -> bool:
        return self.has_local_fragment and self.preset is None

    @property
    def reason_codes(self) -> list[str]:
        return ['request_coverage_unverified', *('unhandled_' + s for s in self.pending_scopes)]

    def audit(self) -> dict:
        return {
            'policy_version': VERSION, 'policy_digest': POLICY_DIGEST,
            'normalized_request': self.normalized_request,
            'request_clauses': list(self.clauses),
            'requested_concepts': list(self.requested_concepts),
            'pending_scopes': list(self.pending_scopes),
            'accepted_entire_request': self.preset is not None,
            # An admission assessment is not an executed subtask or result.
            'delivered_scopes': [],
        }


def assess(query: str, *, has_local_fragment: bool) -> RequestCoverage:
    text = normalize(query)
    selected = whole_request_preset(query)
    concepts = tuple(code for code, pattern in (
        ('pe', r'(?<![A-Z])PE(?![A-Z])|市盈率|PESHISHENME'),
        ('pb', r'(?<![A-Z])PB(?![A-Z])|市净率'),
        ('roe', r'(?<![A-Z])ROE(?![A-Z])|净资产收益率'),
    ) if re.search(pattern, text))
    scopes = tuple(code for code, pattern in TASK_HINTS if re.search(pattern, text))
    return RequestCoverage(
        normalized_request=text, preset=selected,
        has_local_fragment=has_local_fragment or selected is not None,
        clauses=tuple(x.strip() for x in re.split(r'[,，;；。！？?\n]+', text) if x.strip()),
        requested_concepts=concepts,
        pending_scopes=tuple(dict.fromkeys(('knowledge', *scopes))) if selected is None else (),
    )
