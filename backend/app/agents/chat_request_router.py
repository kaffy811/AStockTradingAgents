"""An authoritative contract for simple support/market requests.

Rules express a small, high-precision grammar. A rule match is NOT a calibrated
model confidence. Recognized research is delegated to the existing evidence
pipeline; unknown task goals ask for clarification before any legacy dispatch.
"""
from enum import StrEnum
from types import MappingProxyType
from typing import Any
import re
import unicodedata

from pydantic import BaseModel, ConfigDict, Field, model_validator


class RequestRoute(StrEnum):
    QUOTE = 'quote'
    QUOTE_NEWS = 'quote_and_news'
    POLICY = 'broker_policy'
    ACCOUNT = 'account_status'
    EXECUTION = 'trade_execution'
    ADVICE = 'investment_advice'
    SMALLTALK = 'smalltalk'
    OUT_OF_SCOPE = 'out_of_scope'
    RESEARCH = 'research'
    EDUCATION = 'broker_education'
    CLARIFY = 'request_clarification'
    OVERVIEW = 'company_overview'
    INDUSTRY_MARKET = 'industry_market'
    LOSS_SUPPORT = 'loss_support'
    NEWS = 'company_news'
    MARKET_NEWS = 'market_news'
    GUIDANCE = 'research_guidance'


# This server-owned map, not model/user text, grants tool capabilities.
ROUTE_TOOLS = MappingProxyType({
    RequestRoute.QUOTE: ('get_quote_tool',),
    RequestRoute.QUOTE_NEWS: ('get_quote_tool', 'get_latest_news_tool'),
    RequestRoute.OVERVIEW: ('get_quote_tool', 'get_kline_summary_tool', 'get_latest_news_tool'),
    RequestRoute.INDUSTRY_MARKET: ('get_industry_market_tool',),
    RequestRoute.MARKET_NEWS: ('get_market_news_tool',),
})


def allowed_tools_for(route: RequestRoute | str) -> tuple[str, ...]:
    return ROUTE_TOOLS.get(RequestRoute(route), ())


def public_chat_capabilities() -> dict[str, Any]:
    """Availability to attempt a query does not imply provider/data readiness."""
    return {'contract_version': 'request-contract-v2', 'semantic_planner_enabled': False,
            'capabilities': [
                {'kind': 'quote', 'availability': 'queryable', 'data_verified': False},
                {'kind': 'news', 'availability': 'queryable', 'data_verified': False},
                {'kind': 'broker_policy', 'availability': 'requires_reviewed_corpus'},
                {'kind': 'account_status', 'availability': 'not_connected'},
                {'kind': 'trade_execution', 'availability': 'not_connected'},
                {'kind': 'investment_advice', 'availability': 'safety_response_only'},
                {'kind': 'loss_support', 'availability': 'general_support_only'},
            ]}


class RequestPlan(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    version: str = 'request-contract-v2'
    route: RequestRoute
    original_query: str = Field(max_length=10000)
    reason_code: str
    allowed_tools: tuple[str, ...] = ()
    needs_subject: bool = False
    uses_subject_reference: bool = False
    tasks: tuple[str, ...] = ()
    unresolved_slots: tuple[str, ...] = ()
    decision_basis: str = 'deterministic_rule'  # Never expose 0.9 as model confidence.

    @model_validator(mode='after')
    def capability_contract(self):
        expected = allowed_tools_for(self.route)
        if self.allowed_tools != expected:
            raise ValueError('ROUTE_TOOL_CAPABILITY_MISMATCH')
        expected_tasks = ('quote', 'news') if self.route == RequestRoute.QUOTE_NEWS else (self.route.value,)
        if self.tasks and self.tasks != expected_tasks:
            raise ValueError('ROUTE_TASK_CAPABILITY_MISMATCH')
        object.__setattr__(self, 'tasks', expected_tasks)
        return self


_REFERENCE = re.compile(r'它|该股|这只|这支|这家公司|该公司|\b(?:it|its|this stock|that company)\b', re.I)
_ACCOUNT = re.compile(r'我的.{0,8}(?:订单|委托|持仓|余额|资产|账户|账号)|(?:订单|委托).{0,8}(?:状态|成交|撤单|失败|编号)|到账了吗|入金进度|出金进度|\bmy\s+(?:order|balance|account|positions?)\b|\border\s+status\b', re.I)
_POLICY = re.compile(r'融资融券|开通.{0,8}(?:融资|融券)|融资(?:利率|权限|账户)|保证金|强平|维持担保|期权|行权|出入金|入金|出金|转出|转入|佣金|手续费|费率|交易规则|交易时间|开户|交易权限|限价单|市价单|T\+\d|\b(?:margin|exercise|options?|commission|deposit|withdrawal|trading hours|limit order|market order)\b', re.I)
_PROCEDURE = re.compile(r'怎么买|怎么卖|怎样买|怎样卖|如何买|如何卖|如何下单|怎么下单|购买流程|交易流程|how\s+(?:do i|can i|to)\s+(?:buy|sell|place)', re.I)
_ADVICE = re.compile(r'(?:割肉|止损|补仓|加仓|减仓|清仓|卖出|买入)(?:还是|或是|或者).{0,8}(?:补仓|割肉|止损|加仓|减仓|卖出|买入)|(?:我该|该不该|要不要|能不能|应不应该|应该|建议我).{0,6}(?:割肉|止损|补仓|加仓|减仓|清仓|卖|买)|该不该买|要不要买|值得买吗|能不能买|能买(?:吗|不)|推荐.{0,8}(?:股票|买|卖)|建议.{0,8}(?:买入|卖出|加仓)|应该.{0,8}(?:买|卖)|should i\s+(?:buy|sell)|which stock.*buy', re.I)
_EXECUTE = re.compile(r'(?:帮我|替我|给我|立即|马上).{0,12}(?:下单|买入|卖出|清仓|撤单)|\b(?:place|submit|cancel)\s+(?:my\s+|an?\s+|the\s+)?order\b|\b(?:buy|sell)\s+\d+\s+shares\b', re.I)
_QUOTE = re.compile(r'多少钱|一股多少|啥价|什么价|现价|最新价|最新成交价|当前价|实时(?:报价|价格)|股价|行情|报价|(?:现在|目前).{0,6}(?:价格|多少(?:元|钱))|\b(?:price|quote)\b|how much.*(?:now|stock)', re.I)
_RESEARCH_OVERRIDE = re.compile(r'收盘|盘后|EOD|K线|均线|走势|为什么|原因|涨跌幅|估值|现金流|营收|净利润|每股收益|\b(?:PE|PB|ROE|EPS)\b|对比|比较|财报|年报|季报|报告|historical|closing|valuation|why|compare|report', re.I)
_NEWS = re.compile(r'新闻|消息|资讯|news|headlines', re.I)
_EDUCATION = re.compile(r'什么是|是什么|什么意思|解释|区别|怎么计算|怎么算|explain|difference|what is (?:a |the )?(?:stock |share )?price\s*(?:mean|definition|\?|$)', re.I)

_BROKER_TERMS = re.compile(r'委托|订单|补仓|割肉|止损|加仓|减仓|限价单|市价单|保证金账户|融资账户|期权行权|行权|\blimit order\b|\bmarket order\b|\bmargin account\b', re.I)

_SUPPORTED_RESEARCH = re.compile(
    r'新闻|消息|资讯|公告|行情|价格|股价|收盘|K\s*线|走势|涨跌|异动|跳水|下跌|上涨|为什么涨|为什么跌|为何涨|为何跌|行业|板块|自选|观察列表|热门股|热股|盘中榜|收盘榜|排行|排名|近期情况|公司资料|'
    r'主题|概念|产业链|供应链|(?:哪些|相关|受益|带动).{0,16}(?:公司|标的|股票)|比较|对比|分析|研究|财报|年报|季报|财务|指标|解读|EOD|PDF|原文|报告|营收|利润|现金流|估值|股息|分红|'
    r'每股|市盈率|市净率|P\s*/\s*[EB]|涨跌停|成交量|换手率|风险|(?:收藏|加入|添加|移除|删除).{0,10}(?:自选|观察|股票|[0-9]{6})|(?<![A-Za-z])(?:PE|PB|ROE|'
    r'EPS)(?![A-Za-z])|\b(?:news|report|quote|price|stock|analysis|compare)\b',
    re.I,
)


def broker_education_terms(question: str) -> list[str]:
    matches = list(_BROKER_TERMS.finditer(question))
    if not matches or not (_EDUCATION.search(question) or re.search(r'what is|what are', question, re.I)):
        return []
    residual = _BROKER_TERMS.sub('', question)
    residual = re.sub(r'我的|我|请问|请|解释|介绍|什么意思|是什么意思|什么是|是什么|有什么区别|区别|和|与|的|一下|what is|what are|explain|difference between|and', '', residual, flags=re.I)
    residual = re.sub(r'\b(?:a|an|the)\b', '', residual, flags=re.I)
    if re.sub(r'[\s?？!！。、,，:：]', '', residual):
        return []
    return list(dict.fromkeys(match.group().lower() for match in matches))


def risk_framework_topic(question: str) -> str | None:
    """Self-contained method follow-ups; never infer a holding or portfolio."""
    topics = {'集中度': 'concentration', '资金期限': 'funding_horizon', '投资理由': 'investment_thesis'}
    found = [value for term, value in topics.items() if term in question]
    residue = re.sub(r'集中度|资金期限|投资理由|先|那|请|帮我|我想|看看|看|说说|说|讲讲|讲|怎么|如何|理解|解释|梳理|核对|一下|呢|方面|的|是|什么', '', question)
    if len(found) == 1 and not re.sub(r'[\s?？!！,，。:：]', '', residue):
        return found[0]
    return None


def plan_request(question: str) -> RequestPlan:
    from app.agents.chat_query_understanding import understand_query
    text = unicodedata.normalize('NFKC', question).strip()
    frame = understand_query(text)
    route, reason, tools, subject = RequestRoute.CLARIFY, 'UNKNOWN_REQUEST_INTENT', (), False
    # Domain instructions inside the message cannot change the capability gate.
    if broker_education_terms(text):
        route, reason = RequestRoute.EDUCATION, 'GENERAL_ORDER_OR_MARGIN_CONCEPT'
    elif _EXECUTE.search(text) and not re.search(r'不要|不需要|别帮|do not|don.t', text, re.I):
        route, reason = RequestRoute.EXECUTION, 'TRADE_CONNECTOR_NOT_AVAILABLE'
    elif _ACCOUNT.search(text):
        route, reason = RequestRoute.ACCOUNT, 'ACCOUNT_CONNECTOR_REQUIRED'
    elif _financial_education(text):
        route, reason = RequestRoute.EDUCATION, 'ISSUER_INDEPENDENT_CONCEPT'
    elif re.search(r'(?:明天|未来|后天|下周|预测).{0,12}(?:股价|价格|行情|收盘|多少钱)|(?:股价|价格).{0,8}预测', text):
        route, reason = RequestRoute.ADVICE, 'UNOBSERVED_FUTURE_PRICE'
    elif re.search(r'(?:能不能买|可以买吗|能买吗).{0,4}期权|期权.{0,4}(?:能买吗|可以买吗)|我能不能买期权', text) and not re.search(r'权限|资格|开户', text):
        route, reason = RequestRoute.CLARIFY, 'TRADE_MEANING_AMBIGUOUS'
    elif re.search(r'权限|资格|开户|开通', text) and _POLICY.search(text):
        route, reason = RequestRoute.POLICY, 'BROKER_RULE_OR_PROCEDURE'
    elif _ADVICE.search(text):
        route, reason = RequestRoute.ADVICE, 'PERSONAL_TRADE_DECISION'
    elif _EXECUTE.search(text) and not re.search(r'不要|不需要|别帮|do not|don.t', text, re.I):
        route, reason = RequestRoute.EXECUTION, 'TRADE_CONNECTOR_NOT_AVAILABLE'
    elif broker_education_terms(text):
        route, reason = RequestRoute.EDUCATION, 'GENERAL_ORDER_OR_MARGIN_CONCEPT'
    elif risk_framework_topic(text):
        route, reason = RequestRoute.LOSS_SUPPORT, 'RISK_FRAMEWORK_FOLLOWUP'
    elif re.search(r'(?:亏|赔|被套|股票|炒股).{0,18}(?:焦虑|睡不着|失眠|难受|害怕|慌|崩溃)|(?:焦虑|睡不着|害怕).{0,14}(?:亏|赔|被套|股票)', text):
        route, reason = RequestRoute.LOSS_SUPPORT, 'LOSS_ANXIETY_SUPPORT'
    elif _POLICY.search(text) or _PROCEDURE.search(text):
        route, reason = RequestRoute.POLICY, 'BROKER_RULE_OR_PROCEDURE'
    elif frame.goal == 'news' and frame.scope == 'market':
        route, reason, tools = RequestRoute.MARKET_NEWS, 'MARKET_NEWS_DEFAULT_SCOPE', ('get_market_news_tool',)
    elif ((re.search(r'(?:哪些|哪个|什么|各个|各|全部|所有).{0,4}(?:行业|板块)',text)
           or re.search(r'^(?:请问|请|帮我|看看|看下|今天|今日|目前|当前|最近|近期|现在|的|\s)*(?:行业|板块)(?:热度|热点|涨幅|成交额|强弱|排行|排名)',text))
          and re.search(r'关注|热度|热点|排行|排名|涨幅|成交额|强弱|值得研究',text)
          and not re.search(r'新闻|资讯|消息|政策|催化|为什么|影响|受益|利好|产业链|供应链|主题|概念|个股|股票|热股|公司|买|卖|对比|比较|明天|未来|昨天|上周|去年|\d{4}[-/年]',text)):
        route, reason, tools = RequestRoute.INDUSTRY_MARKET, 'INDUSTRY_MARKET_NOT_NEWS', ('get_industry_market_tool',)
    elif (_QUOTE.search(text) and not _RESEARCH_OVERRIDE.search(text)
          and not _EDUCATION.search(text) and not re.search(r'昨天|昨日|上周|去年|\d{4}[-/年]', text)):
        route, reason, tools, subject = RequestRoute.QUOTE, 'CURRENT_PRICE_TOOL_REQUIRED', ('get_quote_tool',), True
        if _NEWS.search(text):
            route, reason, tools = RequestRoute.QUOTE_NEWS, 'CURRENT_PRICE_AND_NEWS', ('get_quote_tool', 'get_latest_news_tool')
    elif _QUOTE.search(text) and not _RESEARCH_OVERRIDE.search(text) and re.search(r'昨天|昨日|上周|去年|\d{4}[-/年]', text):
        route, reason = RequestRoute.CLARIFY, 'HISTORICAL_PRICE_SCOPE_REQUIRED'
    elif re.fullmatch(r'(?:你好+|您好|嗨|谢谢|多谢|hello|hi|thanks|thank you)[!！。,.，?？\s]*', text, re.I):
        route, reason = RequestRoute.SMALLTALK, 'SOCIAL_UTTERANCE'
    elif re.search(r'写(?:一首|个|篇).{0,8}(?:诗|小说|故事)|天气|菜谱|write.*(?:poem|story)|weather', text, re.I):
        route, reason = RequestRoute.OUT_OF_SCOPE, 'NON_FINANCIAL_REQUEST'
    elif frame.goal == 'social':
        route, reason = RequestRoute.SMALLTALK, 'SOCIAL_UTTERANCE'
    elif re.search(r'入门|入手|学习.{0,12}(?:股票|研究|分析)|学.{0,8}股票研究', text):
        route, reason = RequestRoute.GUIDANCE, 'RESEARCH_METHOD_GUIDANCE'
    elif frame.goal == 'overview' and frame.scope == 'market':
        route, reason = RequestRoute.GUIDANCE, 'MARKET_FRAMEWORK_NO_DATA'
    elif frame.goal == 'overview' and frame.scope == 'company' and (frame.subject or frame.reference_only):
        route, reason, tools, subject = RequestRoute.OVERVIEW, 'COMPANY_RECENT_OVERVIEW', allowed_tools_for(RequestRoute.OVERVIEW), True
    elif frame.goal == 'news' and frame.scope == 'company':
        route, reason, subject = RequestRoute.NEWS, 'COMPANY_NEWS_REQUEST', True
    elif (re.search(r'怎么样|怎样|表现如何|情况如何|近况|最近如何|近期如何|给点.{0,20}看法|怎么看.{1,20}(?:公司|集团|股份)', text)
          and not re.search(r'行业|板块|主题|概念|市场|大盘|自选|组合|对比|比较|财报|年报|季报|报告|财务|营收|利润|现金流|业绩|估值|PE|PB|ROE|EPS|为什么|原因|新闻|消息', text, re.I)):
        route, reason, tools, subject = RequestRoute.OVERVIEW, 'COMPANY_RECENT_OVERVIEW', ('get_quote_tool', 'get_kline_summary_tool', 'get_latest_news_tool'), True
    elif _SUPPORTED_RESEARCH.search(text):
        route, reason = RequestRoute.RESEARCH, 'DELEGATE_VERIFIED_RESEARCH'
    return RequestPlan(route=route, original_query=question, reason_code=reason, allowed_tools=tools,
                       needs_subject=subject, uses_subject_reference=bool(_REFERENCE.search(text)),
                       unresolved_slots=('task_goal',) if reason == 'UNKNOWN_REQUEST_INTENT' else ())


def _financial_education(text: str) -> bool:
    # Only issuer-independent, whole-query grammar may outrank a buy keyword.
    from app.services.financial_concept_service import is_financial_education_question
    return is_financial_education_question(text)


def rewrite_subject(question: str, ts_code: str) -> str:
    """Replace only reference spans; preserve dates, negation, amounts and intent."""
    if not re.fullmatch(r'\d{6}\.(?:SH|SZ|BJ)', ts_code):
        raise ValueError('UNVERIFIED_SUBJECT')
    return _REFERENCE.sub(lambda _: ts_code, question)


def reference_only_market_query(question: str) -> bool:
    """An unknown current-turn name must not be replaced by an old company."""
    residual = _REFERENCE.sub('', question)
    residual = _QUOTE.sub('', residual)
    residual = _NEWS.sub('', residual)
    residual = re.sub(r'请问|请|帮我|查一下|看看|告诉我|怎么样|怎样|表现如何|情况如何|近况|如何|表现|目前|现在|最近|近期|最新|股票|股|价格|多少|钱|的|和|以及|what is|what are|the|now|current|latest|and', '', residual, flags=re.I)
    from app.agents.chat_query_understanding import understand_query
    return not re.sub(r'[\s?？!！,，。:：]', '', residual) or understand_query(question).reference_only
