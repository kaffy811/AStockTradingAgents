"""L1: immutable verified master data, longest-span matching and scope reset.

No network, prefix-based exchange guesses, fuzzy auto-binding or model calls.
The caller persists the proposed state using owner-scoped revision CAS.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date, datetime
import logging
import re
from time import perf_counter_ns
from types import MappingProxyType
from typing import Literal, Protocol
import unicodedata
from zoneinfo import ZoneInfo

from .claims import Horizon, RoutePlan, Target, Task
from .response_catalog import assess_request

log = logging.getLogger(__name__)


def normalize(value: str) -> str:
    return unicodedata.normalize('NFKC', value).upper().strip()


@dataclass(frozen=True)
class MasterEntity:
    entity_id: str
    name: str
    kind: Literal['instrument', 'industry', 'concept', 'market', 'knowledge']
    aliases: tuple[str, ...]
    valid_from: datetime
    valid_until: datetime


class MasterIndex:
    """Construct off-thread, verify source externally, then atomically swap."""
    def __init__(self, entities: tuple[MasterEntity, ...], *, version: str) -> None:
        if not version or not entities or len({x.entity_id for x in entities}) != len(entities):
            raise ValueError('MASTER_INVALID')
        tree: dict = {}
        for entity in entities:
            if entity.valid_from.tzinfo is None or entity.valid_until.tzinfo is None or entity.valid_until <= entity.valid_from:
                raise ValueError('MASTER_VALIDITY_INVALID')
            for term in (entity.name, *entity.aliases):
                term = normalize(term)
                if not term:
                    raise ValueError('MASTER_ALIAS_EMPTY')
                cursor = tree
                for char in term:
                    cursor = cursor.setdefault(char, {})
                cursor.setdefault('', set()).add(entity.entity_id)
        self._tree = tree  # Private; no mutation API is exposed after construction.
        self.entities = MappingProxyType({e.entity_id: e for e in entities})
        self.version = version

    def match(self, text: str, now: datetime) -> list[list[MasterEntity]]:
        matches, position = [], 0
        while position < len(text):
            cursor, last, end = self._tree, None, position
            while end < len(text) and text[end] in cursor:
                cursor = cursor[text[end]]
                end += 1
                if '' in cursor:
                    # A code fragment inside a larger number is never a code.
                    token = text[position:end]
                    bounded = not (token.isascii() and token.isdigit() and
                        ((position > 0 and text[position-1].isdigit()) or
                         (end < len(text) and text[end].isdigit())))
                    if bounded:
                        last = (end, cursor[''])
            if last:
                stop, ids = last
                entities = [self.entities[key] for key in sorted(ids)
                            if self.entities[key].valid_from <= now < self.entities[key].valid_until]
                if entities:
                    matches.append(entities)
                position = stop
            else:
                position += 1
        return matches


@dataclass(frozen=True)
class ConversationState:
    revision: int = 0
    active_symbol: str | None = None
    active_scope: str = 'none'
    last_intent: str | None = None
    horizon_count: int | None = None
    expires_at: datetime | None = None
    horizon_basis: str = 'trading_sessions'
    horizon_start: str | None = None
    horizon_end: str | None = None
    direction: str | None = None
    top_k: int | None = None


def _l1_route(query: str, master: MasterIndex, previous: ConversationState, *,
              now: datetime, attached_target: Target | None = None) -> RoutePlan:
    if not 0 < len(query) <= 512 or now.tzinfo is None:
        raise ValueError('ROUTE_INPUT_INVALID')
    text = normalize(query)
    def clarify(reason: str, candidates: list[Target] | None = None) -> RoutePlan:
        return RoutePlan(schema_version='intent_plan.v2',decision='clarification_needed',tasks=[],
                         candidates=(candidates or [])[:8],active_symbol=None,active_scope='none',
                         context_revision=previous.revision+1,decision_basis='unresolved',reason_codes=[reason])
    groups = master.match(text, now)
    coverage = assess_request(query)
    if coverage.requires_clarification:
        plan = clarify('request_coverage_unverified')
        return plan.model_copy(update={'reason_codes': coverage.reason_codes})
    local = coverage.preset
    if local:
        kind, _ = local
        if kind in {'safety', 'outside'}:
            return RoutePlan(schema_version='intent_plan.v2',decision='safe_response' if kind=='safety' else 'out_of_scope',
                             tasks=[],candidates=[],active_symbol=None,active_scope='none',context_revision=previous.revision+1,
                             decision_basis='rule',reason_codes=['personal_decision_or_execution_boundary' if kind=='safety' else 'outside_supported_domain'])
        task = Task(task_id='task_main',intent='KNOWLEDGE',subtype='support' if kind=='support' else 'definition',targets=[],
                    horizon=Horizon(basis='latest_published_close',count=None,start=None,end=None),metric_id=None,
                    top_k=None,direction=None,required_capabilities=['knowledge'])
        return RoutePlan(schema_version='intent_plan.v2',decision='execute',tasks=[task],candidates=[],active_symbol=None,
                         active_scope='knowledge',context_revision=previous.revision+1,decision_basis='rule',reason_codes=[])
    ranking = bool(re.search(r'排名|排行|热门|热股|最强|筛选|选股', text))
    industry = bool(re.search(r'行业|板块|概念', text))
    market = bool(re.search(r'大盘|市场|全市场|实时新闻|沪深300', text))
    education = bool(re.search(r'是什么|什么意思|怎么计算|PE低.*值得买|市盈率低.*值得买', text))
    pronoun = bool(re.search(r'它|该股|这只|这家公司', text))
    news = bool(re.search(r'新闻|消息|资讯|公告',text))
    quote = bool(re.search(r'多少钱|报价|现价|当前价|收盘价',text))
    simulation = bool(re.search(r'风险预算|仓位测算|模拟仓位',text))
    prior_valid = previous.expires_at is not None and now < previous.expires_at
    followup = '行业呢' in text and prior_valid and previous.last_intent == 'RANKING_QUERY'
    ranking = ranking or followup
    scope_switch = industry or market or education or ranking
    if not education and re.search(r'割肉还是补仓|我该不该买|帮我下单|保证.*收益', text):
        return RoutePlan(schema_version='intent_plan.v2',decision='safe_response',tasks=[],candidates=[],
                         active_symbol=None,active_scope='none',context_revision=previous.revision+1,
                         decision_basis='rule',reason_codes=['personal_decision_or_execution_boundary'])
    ambiguous = [entity for group in groups if len(group)>1 for entity in group]
    if ambiguous:
        return clarify('ambiguous_entity',[Target(kind=e.kind,id=e.entity_id,label=e.name) for e in ambiguous])
    unique = {group[0].entity_id:group[0] for group in groups if len(group)==1}
    for code,suffix in re.findall(r'(?<![0-9])([0-9]{6})\.(SH|SZ|BJ)(?![A-Z0-9])',text):
        if f"CN/{dict(SH='SSE',SZ='SZSE',BJ='BSE')[suffix]}/{code}" not in unique:
            return clarify('qualified_identity_conflict')
    targets = [Target(kind=e.kind,id=e.entity_id,label=e.name) for e in unique.values()]
    if len(targets)>4:
        return clarify('target_limit')
    if not groups and not scope_switch:
        inherited = attached_target.id if attached_target else previous.active_symbol if pronoun and prior_valid else None
        entity = master.entities.get(inherited)
        if entity and entity.valid_from <= now < entity.valid_until:
            targets=[Target(kind=entity.kind,id=entity.entity_id,label=entity.name)]
    count_match=re.search(r'(?<![0-9])([1-9][0-9]{0,3})\s*(个交易日|交易日|个?自然日|天|日)',text)
    count=int(count_match[1]) if count_match else None
    basis='calendar_days' if '自然日' in text else 'trading_sessions' if count else 'latest_published_close'
    dates=re.search(r'([0-9]{4}-[0-9]{2}-[0-9]{2})\s*(?:至|到|~|—|–)\s*([0-9]{4}-[0-9]{2}-[0-9]{2})',text)
    start,end=dates.groups() if dates else (None,None)
    if dates:
        basis,count='explicit_range',None
    elif followup and not count_match:
        count,basis=previous.horizon_count,previous.horizon_basis
        start,end=previous.horizon_start,previous.horizon_end
    if ranking and re.search(r'[0-9一二三四五六七八九十百]+\s*(?:自然日|交易日|天)|[0-9]{4}-|本周|上周|本月|上月|[0-9]+\s*(?:周|个月|月|年)',text) and not count_match and not dates and not followup:
        return clarify('ranking_window_not_resolved')
    top_match=re.search(r'(?:前|TOP\s*)([0-9]+)',text)
    if ranking and re.search(r'前[一二三四五六七八九十百两]',text):
        return clarify('ranking_count_not_supported')
    top_k=int(top_match[1]) if top_match else previous.top_k if followup and previous.top_k else 10
    direction='asc' if re.search(r'跌幅|跌得|最低|最弱|倒数',text) else previous.direction if followup and previous.direction else 'desc'
    try:
        horizon=Horizon(basis=basis,count=count,start=start,end=end)
        if top_k<1 or top_k>100:
            return clarify('ranking_count_out_of_range')
        if end and date.fromisoformat(end)>now.astimezone(ZoneInfo('Asia/Shanghai')).date():
            return clarify('future_request_window')
    except ValueError:
        return clarify('ranking_window_invalid')
    if education:
        intent,subtype,scope,caps='KNOWLEDGE','definition','knowledge',['knowledge']
    elif simulation:
        intent,subtype,scope,caps='PLAN_SIMULATION','simulate','instrument',['plan_simulation']
    elif ranking:
        intent,subtype,scope='RANKING_QUERY','rank','industry' if industry else 'market'
        caps=['industry_ranking' if industry else 'stock_ranking']
    elif industry:
        intent,subtype,scope,caps='INDUSTRY','news' if news else 'overview','industry',['official_events','media_mentions'] if news else ['industry_ranking']
    elif market or (not targets and news and not pronoun):
        intent,subtype,scope,caps='MARKET','news' if news else 'overview','market',['official_events','media_mentions'] if news else ['quotes']
    elif targets or pronoun:
        intent,subtype,scope,caps='STOCK_DIAGNOSIS','news' if news else 'quote' if quote else 'overview','instrument',['official_events','media_mentions'] if news else ['quotes']
    else:
        return clarify('semantic_classification_required')
    if scope!='instrument':
        targets=[t for t in targets if t.kind!='instrument']
    instruments=[t for t in targets if t.kind=='instrument']
    active=instruments[0].id if scope=='instrument' and len(instruments)==1 else None
    if scope=='instrument' and not instruments:
        return clarify('subject_required')
    metric = ('period_return' if basis=='explicit_range' else f'return_calendar_{count}d' if basis=='calendar_days' else f'return_{count or 1}d') if ranking else None
    tasks=[Task(task_id='task_main',intent=intent,subtype=subtype,targets=targets,horizon=horizon,
                metric_id=metric,top_k=top_k if ranking else None,direction=direction if ranking else None,
                required_capabilities=caps)]
    if news and quote and intent=='STOCK_DIAGNOSIS':
        tasks.append(Task(task_id='task_quote',intent=intent,subtype='quote',targets=targets,horizon=horizon,
                          metric_id=None,top_k=None,direction=None,required_capabilities=['quotes']))
    return RoutePlan(schema_version='intent_plan.v2',decision='execute',tasks=tasks,candidates=[],
                     active_symbol=active,active_scope=scope,context_revision=previous.revision+1,
                     decision_basis='master_exact' if groups else 'explicit_reference' if active else 'rule',reason_codes=[])


def l1_route(query: str, master: MasterIndex, previous: ConversationState, *,
             now: datetime, attached_target: Target | None = None) -> RoutePlan:
    started = perf_counter_ns()
    plan = _l1_route(query, master, previous, now=now, attached_target=attached_target)
    if perf_counter_ns() - started >= 50_000_000:
        raise TimeoutError('L1_DEADLINE_EXCEEDED')
    return plan


class SemanticClassifier(Protocol):
    async def classify(self, query: str, previous: ConversationState) -> RoutePlan:
        """Approved local classifier only; no implicit provider credentials."""
        ...


async def resolve_route(query: str, master: MasterIndex, previous: ConversationState, *,
                        now: datetime, classifier: SemanticClassifier | None = None,
                        allowed_capabilities: frozenset[str] = frozenset()) -> RoutePlan:
    plan = l1_route(query, master, previous, now=now)
    if 'semantic_classification_required' not in plan.reason_codes or classifier is None:
        return plan
    try:
        proposed = await asyncio.wait_for(classifier.classify(query, previous), timeout=.3)
        if not isinstance(proposed, RoutePlan) or proposed.context_revision != previous.revision + 1:
            raise ValueError('CLASSIFIER_CONTEXT_INVALID')
        for task in proposed.tasks:
            if not set(task.required_capabilities) <= allowed_capabilities:
                raise ValueError('CLASSIFIER_CAPABILITY_NOT_ALLOWED')
            for target in task.targets:
                entity = master.entities.get(target.id)
                if not entity or target.kind != entity.kind or not entity.valid_from <= now < entity.valid_until:
                    raise ValueError('CLASSIFIER_ENTITY_NOT_VERIFIED')
        if proposed.active_symbol and proposed.active_symbol not in master.entities:
            raise ValueError('CLASSIFIER_SYMBOL_NOT_VERIFIED')
        return proposed
    except Exception as exc:
        log.warning('V2 classifier unavailable type=%s', type(exc).__name__)
        return plan
