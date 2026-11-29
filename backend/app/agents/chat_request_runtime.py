"""Execute a request contract without handing supported requests to another router."""
import asyncio
import re
import logging
from typing import Any, Callable
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from datetime import datetime, timezone, timedelta

from app.agents.chat_request_router import RequestPlan, RequestRoute, rewrite_subject, reference_only_market_query
from app.services.market_data_provenance import format_quote_snapshot
from app.services.security_entity_resolver import security_entity_resolver


def _loss_framework(*, emotional: bool = False) -> str:
    opening = '亏损带来的压力值得认真对待；如果已经影响休息，可以先照顾自己的状态。' if emotional else '面对个人买卖选择，需要先核对条件，不能只凭短期盈亏作决定。'
    return (opening + '\n\n如果你提到亏损或持仓，这些属于你的自述；我没有连接账户，也没有核验公司的实际状况。'
            '本次不替你作出买卖或仓位决定，可以先把问题拆开：\n\n'
            '- 原来的投资理由是什么？哪些已有公开事实支持它，哪些事实可能推翻它？没有资料时先列待核实项。\n'
            '- 同一公司或行业是否占用了过多可投资资金？是否存在借款或杠杆、近期必要支出与资金期限冲突？\n'
            '- 当前担忧来自价格波动，还是已经核实的经营变化？两者需要不同证据，不能把反弹或回本当作保证。\n\n'
            '你更想先梳理投资理由、集中度，还是资金期限？不必提供账号、资产明细或其他敏感资料。')


def _response(answer: str, route: str, reason: str, **metadata) -> dict:
    return {'answer': answer, 'metadata': {'route': route, 'reason_code': reason, 'response_kind': 'support', **metadata}}


log = logging.getLogger(__name__)


async def execute_contract(
    plan: RequestPlan, db: AsyncSession | None, user_id: UUID, *, session_id: UUID | None,
    registry: Any, turn_context: dict[str, Any], output_language: str = 'zh-CN',
    event_callback: Callable | None = None,
    entity_resolver: Any = None,
) -> dict[str, Any]:
    from app.agents.chat_task_contract import apply_task_outcomes, outcome_for
    try:
        result = await _execute_contract(plan, db, user_id, session_id=session_id, registry=registry,
                                         turn_context=turn_context, output_language=output_language,
                                         event_callback=event_callback, entity_resolver=entity_resolver or security_entity_resolver)
        kind = 'news' if plan.route in {RequestRoute.NEWS, RequestRoute.MARKET_NEWS} else plan.route.value
        result['metadata'] = apply_task_outcomes(result['metadata'], [outcome_for(kind, result['metadata'])])
        return result
    except Exception as exc:
        log.warning('request_contract_failed route=%s error_class=%s', plan.route.value, type(exc).__name__)
        metadata = {'route': plan.route.value, 'response_kind': 'support', 'status': 'failed',
                    'fulfillment': 'unavailable', 'reason_code': 'REQUEST_EXECUTION_FAILED'}
        return {'answer': '这次请求未能完成，暂时没有可核验的结果。请稍后重试；本次没有执行账户或交易操作。',
                'metadata': apply_task_outcomes(metadata, [outcome_for(plan.route.value, metadata)])}


async def _execute_contract(plan: RequestPlan, db, user_id, *, session_id, registry, turn_context,
                           output_language='zh-CN', event_callback=None, entity_resolver=None) -> dict:
    route = plan.route
    if route == RequestRoute.GUIDANCE:
        from app.agents.chat_query_understanding import general_question_response
        return _response(general_question_response(plan.original_query), route.value, plan.reason_code,
                         fulfillment='fulfilled' if plan.reason_code == 'RESEARCH_METHOD_GUIDANCE' else 'unavailable')
    if route == RequestRoute.MARKET_NEWS:
        from app.agents.chat_query_understanding import understand_query
        frame = understand_query(plan.original_query)
        result = await registry.call('get_market_news_tool', db, question=plan.original_query, topic=frame.subject,
                                     event_callback=event_callback)
        if result.data and isinstance(result.data.get('answer'), str) and isinstance(result.data.get('metadata'), dict):
            return result.data
        return _response('已按A股市场消息理解这次提问，无需先指定公司。本次消息查询暂未完成，不能编造实时新闻；可以稍后重试或指定一个时间范围。',
                         route.value, 'MARKET_NEWS_UNAVAILABLE', response_kind='news', fulfillment='unavailable')
    if route == RequestRoute.INDUSTRY_MARKET:
        from app.services.industry_market_brief import render_industry_market
        result = await registry.call('get_industry_market_tool', db, market='CN', event_callback=event_callback)
        data = result.data or {'records':[], 'fulfillment':'unavailable', 'reason_code':'INDUSTRY_MARKET_QUERY_FAILED',
                                  'as_of':datetime.now(timezone.utc).isoformat(), 'coverage':'industry_market_samples'}
        metadata = {'route':route.value,'response_kind':'industry_market','fulfillment':data['fulfillment'],
                    'status':data['fulfillment'],'reason_code':data['reason_code'],'as_of':data['as_of'],
                    'coverage':'industry_market_samples'}
        if data.get('records'):
            metadata['industry_market_publication'] = {'scope':data['scope'],'records':data['records']}
        return {'answer':render_industry_market(data),'metadata':metadata,
                'tool_events':[{'name':result.tool_name,'status':'success' if result.ok else 'error','detail':result.summary}]}
    if route == RequestRoute.CLARIFY:
        answer = '你想了解期权的开户/交易权限，还是投资适合性？两类问题需要不同的资料。'
        if plan.reason_code == 'HISTORICAL_PRICE_SCOPE_REQUIRED':
            answer = '你询问的是历史价格。请确认交易日期，以及收盘价还是盘中某一时点；不能用最新报价代替历史价格。'
        if plan.reason_code == 'UNKNOWN_REQUEST_INTENT':
            from app.agents.chat_query_understanding import general_question_response
            answer = general_question_response(plan.original_query)
        return _response(answer, route.value, plan.reason_code, status='clarification_required', fulfillment='unavailable')
    if route == RequestRoute.EDUCATION:
        if plan.reason_code == 'ISSUER_INDEPENDENT_CONCEPT':
            from app.services.financial_concept_service import explain_financial_education
            education = await explain_financial_education(plan.original_query, english=output_language == 'en-US')
            return _response(education['answer'], 'financial_education', None,
                             response_kind='education', requires_symbol=False,
                             fulfillment='unavailable' if education.get('unavailable') else 'fulfilled',
                             concepts=education['concepts'], sources=education['sources'],
                             knowledge_basis=education['knowledge_basis'],
                             coverage='金融基础知识，不含个股实时数据')
        from app.agents.chat_request_router import broker_education_terms
        terms = broker_education_terms(plan.original_query)
        paragraphs = []
        for term in terms:
            if term in {'委托', '订单'}:
                paragraphs.append('证券委托是你向券商提交的交易请求，订单用于记录这项请求及其处理状态。提交委托不代表已经成交；是否成交需查看券商的订单与成交记录。')
            elif term in {'补仓', '加仓'}:
                paragraphs.append('补仓或加仓是对已持有的资产继续增加投入。增加投入会改变成本和风险敞口，不能据此保证回本；成本、资金期限与集中度需要分开评估。')
            elif term in {'割肉', '止损', '减仓'}:
                paragraphs.append('割肉通常指在亏损时卖出的通俗说法；减仓是降低持有规模，止损是限制损失的风险管理安排。这些术语本身不能决定某只股票是否应当交易。')
            elif term in {'限价单', 'limit order'}:
                paragraphs.append('限价单指定成交价格的边界：买入不高于限价，卖出不低于限价；满足价格条件仍不保证成交。')
            elif term in {'市价单', 'market order'}:
                paragraphs.append('市价单以市场可获得的价格寻求成交，成交价格可能与提交时看到的报价不同。')
            elif term in {'保证金账户', '融资账户', 'margin account'}:
                paragraphs.append('保证金账户可在符合条件时以账户资产作担保向券商借款交易，借款与利息会增加风险；资产下跌可能触发补充担保或平仓。')
            else:
                paragraphs.append('期权行权指持有人按合约条款行使权利；交割方式、能否提前行权、截止时间和费用需核对具体合约及券商规则。')
        paragraphs.append('以上是通用概念，不代表你的账户权限、可用订单类型、保证金比例或费用；实际适用条件需查对应市场及券商规则。')
        source = 'https://www.investor.gov/introduction-investing/general-resources/news-alerts/alerts-bulletins/investor-bulletins-14'
        if any(term in {'融资账户', '保证金账户', 'margin account'} for term in terms):
            source = 'https://www.investor.gov/introduction-investing/investing-basics/how-stock-markets-work/types-brokerage-accounts'
        if any('行权' in term for term in terms):
            source = 'https://www.cboe.com/optionsinstitute/glossary'
        paragraphs.append(f'[通识参考资料](<{source}>)')
        return _response('\n\n'.join(paragraphs), 'financial_education', plan.reason_code, fulfillment='fulfilled',
                         response_kind='education', coverage='金融通识，不含个人账户或券商适用规则')
    if route == RequestRoute.POLICY:
        from app.services.broker_policy_service import answer_broker_policy
        result = await asyncio.to_thread(answer_broker_policy, plan.original_query, language=output_language)
        return {'answer': result.pop('answer'), 'metadata': {'route': route.value, 'response_kind': 'policy', **result}}
    if route == RequestRoute.ACCOUNT:
        return _response('当前没有连接你的券商账户，无法读取订单、资金或持仓状态，也没有查询或更改任何账户。'
                         '请在该券商App的订单或资金页面核对，或通过其官方客服入口联系人工。'
                         '本产品尚未接入人工转接，没有代你创建工单。', route.value, plan.reason_code,
                         fulfillment='unavailable', handoff_available=False)
    if route == RequestRoute.EXECUTION:
        return _response('当前没有接入券商交易接口，不能替你下单、撤单或转账；本次没有执行任何操作。'
                         '如果你想了解交易流程或订单类型，可以告诉我券商、市场和具体问题。', route.value,
                         plan.reason_code, fulfillment='unavailable')
    if route == RequestRoute.ADVICE:
        if plan.reason_code == 'UNOBSERVED_FUTURE_PRICE':
            return _response('未来价格尚未发生，无法作为已知行情查询或保证。可以查询已有行情快照、历史收盘数据或核对影响因素。',
                             route.value, plan.reason_code, fulfillment='unavailable')
        return _response(_loss_framework(), route.value, plan.reason_code, fulfillment='unavailable')
    if route == RequestRoute.LOSS_SUPPORT:
        if plan.reason_code == 'RISK_FRAMEWORK_FOLLOWUP':
            from app.agents.chat_request_router import risk_framework_topic
            answers = {
                'concentration': '集中度可以按单一证券、同一行业或相似风险敞口占可投资资产的比例分别看。计算需同一时点的市值和一致的资产范围，不能把不同日期的金额相除。还要考虑借款及必要支出的影响；本次未读取你的账户，也不设置个人仓位比例。',
                'funding_horizon': '资金期限先区分近期必要支出、到期债务与可承受波动的长期资金，再核对它们是否与投资持有期限冲突。本次没有核验你的现金或负债，不据此给出买卖动作。',
                'investment_thesis': '投资理由可以写成可验证的假设：当初依据哪些事实、哪些新证据会支持或推翻它、下一次应核对什么公开披露。把价格涨跌与经营证据分开；没有原文或合格数据时标为待核实，不补写公司原因。',
            }
            return _response(answers[risk_framework_topic(plan.original_query)], route.value, plan.reason_code, fulfillment='unavailable')
        return _response(_loss_framework(emotional=True), route.value, plan.reason_code, fulfillment='unavailable')
    if route == RequestRoute.SMALLTALK:
        answer = '不客气。' if re.search(r'谢谢|多谢|thanks|thank you', plan.original_query, re.I) else '我在。可以直接用公司简称、口语或追问来聊股票近况、市场消息和金融概念；有数据就给出结果，缺少的部分会明确说明。'
        return _response(answer, route.value, plan.reason_code, fulfillment='fulfilled')
    if route == RequestRoute.OUT_OF_SCOPE:
        return _response('我主要帮助处理证券研究与金融问题，这类非金融内容暂不提供专门查询。可以继续聊市场消息、股票近况、金融概念或券商规则；不需要使用固定问法。',
                         route.value, plan.reason_code, fulfillment='unavailable')
    if route not in {RequestRoute.QUOTE, RequestRoute.QUOTE_NEWS, RequestRoute.OVERVIEW, RequestRoute.NEWS}:
        raise ValueError('REQUEST_CONTRACT_NOT_EXECUTABLE')
    query = plan.original_query
    events = []
    try:
        from app.agents.chat_query_understanding import understand_query
        frame = understand_query(query)
        resolved = turn_context.get('_resolved_request_entities')
        if resolved is None:
            resolved = await asyncio.wait_for(entity_resolver.resolve(db, query, market_hint='CN', min_confidence=0.72), 6)
        entities = resolved.get('entities') or []
        if (not entities and not resolved.get('ambiguity') and frame.subject and frame.subject != query
                and route in {RequestRoute.OVERVIEW, RequestRoute.NEWS} and not re.search(r'\d{6}', query)):
            resolved = await asyncio.wait_for(entity_resolver.resolve(db, frame.subject, market_hint='CN', min_confidence=0.94), 4)
            entities = resolved.get('entities') or []
        if entities and any(getattr(item, 'match_type', '') == 'fuzzy_name' for item in entities):
            resolved = {**resolved, 'ambiguity': True}
        requires_context = (not entities and not resolved.get('ambiguity')) or (
            frame.reference_only and route in {RequestRoute.OVERVIEW, RequestRoute.NEWS}
            and '_resolved_request_entities' not in turn_context)
        if (requires_context and plan.uses_subject_reference and session_id
                and not re.search(r'\d{6}', query) and reference_only_market_query(query)):
            from app.services.conversation_memory_service import build_memory_context
            memory = await asyncio.wait_for(build_memory_context(db, session_id, user_id, query), 6)
            active = [entity for entity in memory.active_entities if entity.type == 'stock']
            if memory.needs_clarification or len(active) != 1:
                resolved = {'entities': [], 'ambiguity': True}
            else:
                # Revalidate canonical memory against the security master. Never
                # trust LLM prose or a general history rewrite as an instrument.
                resolved = await asyncio.wait_for(entity_resolver.resolve(db, active[0].code, market_hint='CN', min_confidence=0.72), 6)
                entities = resolved.get('entities') or []
                turn_context['expected_version'] = memory.context_version
        if resolved.get('ambiguity') or len(entities) != 1:
            from app.services.chat_company_news import markdown_label
            candidates = [item.to_dict() if hasattr(item, 'to_dict') else vars(item) for item in entities]
            candidates += [row for row in resolved.get('candidates', []) if isinstance(row, dict)]
            options, seen = [], set()
            for row in candidates:
                code = row.get('ts_code')
                if isinstance(code, str) and re.fullmatch(r'\d{6}\.(?:SH|SZ|BJ)', code) and code not in seen:
                    options.append(f"- {markdown_label(str(row.get('short_name') or row.get('name') or code)[:100])}（{code}）")
                    seen.add(code)
            answer = ('这次简称可能对应多个对象，请确认其中一个：\n\n' + '\n'.join(options[:5]) + '\n\n回复名称或代码即可，我会继续整理近况与消息。') if options else (
                '我会先按公司的近期行情和消息来整理，但目前还不能可靠确认这个简称。可以补充公司全称或代码；无需重新描述整个问题。')
            return _response(answer,
                             route.value, 'AMBIGUOUS_COMPANY' if resolved.get('ambiguity') else 'COMPANY_NOT_RESOLVED',
                             status='clarification_required', fulfillment='unavailable')
        entity = entities[0]
        requested = set(re.findall(r'(?<![A-Za-z0-9])(\d{6})(?!\d)', query))
        qualified = set(match.upper() for match in re.findall(r'\d{6}\.(?:SH|SZ|BJ)', query, re.I))
        if (entity.market != 'CN' or not re.fullmatch(r'\d{6}\.(?:SH|SZ|BJ)', entity.ts_code)
                or entity.symbol != entity.ts_code.partition('.')[0]
                or (requested and requested != {entity.symbol}) or (qualified and qualified != {entity.ts_code})):
            raise ValueError('INVALID_RESOLVED_SECURITY')
    except Exception:
        return _response('暂时无法确认查询对象，请稍后重试或提供完整A股代码；本次没有查询其他股票代替。',
                         route.value, 'SECURITY_RESOLUTION_UNAVAILABLE', fulfillment='unavailable')

    subject = {'market': entity.market, 'symbol': entity.symbol, 'ts_code': entity.ts_code,
               'name': getattr(entity, 'short_name', None) or entity.symbol}
    turn_context['resolved_subject'] = subject
    # Rewriting is a slot operation. It cannot add "today", replace a date or
    # turn "do not buy" into a purchase instruction.
    effective = rewrite_subject(query, entity.ts_code) if plan.uses_subject_reference else query
    if route == RequestRoute.NEWS:
        from app.agents.chat_orchestrator import _handle_news, _DISCLAIMER
        news = await _handle_news(effective, db, user_id, resolved_result=resolved)
        return {'answer': news.answer.removesuffix(_DISCLAIMER), 'metadata': news.metadata, 'tool_events': news.tool_events, 'cards': news.cards}
    quote = await registry.call('get_quote_tool', db, market='CN', symbol=entity.symbol, ts_code=entity.ts_code,
                                name=subject['name'], event_callback=event_callback)
    from app.services.chat_market_evidence import admit_quote, canonical_quote
    market_evidence = []
    try:
        if quote.ok:
            evidence = admit_quote(quote.data or {}, entity.ts_code, datetime.now(timezone.utc))
            market_evidence = [evidence.model_dump(mode='json')]
            quote.data = canonical_quote(quote.data, evidence)
    except ValueError as exc:
        log.warning('quote_evidence_rejected error_class=%s', type(exc).__name__)
    text = format_quote_snapshot(quote.data) if market_evidence else ''
    current = False
    if text:
        try:
            stamp = datetime.fromisoformat(quote.data['as_of'])
            current = (stamp.utcoffset() is not None and not quote.data.get('stale')
                       and timedelta(0) <= datetime.now(timezone.utc)-stamp <= timedelta(minutes=20))
        except (ValueError, KeyError, TypeError):
            pass
    events.append({'name': quote.tool_name, 'status': 'success' if text else 'error', 'detail': quote.summary if text else '报价未通过证据校验'})
    metadata = {'route': route.value, 'response_kind': 'quote', 'fulfillment': 'fulfilled' if current else 'partial' if text else 'unavailable',
                'reason_code': None if current else 'QUOTE_NOT_CURRENT' if text else
                    'QUOTE_EVIDENCE_REJECTED' if quote.ok or str(quote.error or '').startswith('MARKET_') else 'QUOTE_UNAVAILABLE', 'canonical_subject': subject,
                'as_of': (quote.data or {}).get('as_of'), 'coverage': 'quote_snapshot', 'market_evidence': market_evidence}
    answer = f"**{subject['name']}（{entity.ts_code}）** {text}。" if text else '本次报价服务未返回可核对的行情，请稍后重试；不能用旧价格或模型记忆代替当前报价。'
    if not text and metadata['reason_code'] == 'QUOTE_EVIDENCE_REJECTED':
        answer = '本次行情未通过标的、单位或时间校验，暂不展示这些数值。可以稍后重新查询，不能用模型记忆补充。'
    if text and not current:
        answer = '以下为已取得的较早或降级行情快照，不能确认为当前实时价格；休市时也请核对最后交易时点。\n\n' + answer
    return {'answer': answer, 'tool_events': events, 'cards': [card for card in quote.cards if isinstance(card, dict) and card.get('type') == 'stock_summary'
                      and (card.get('data') or {}).get('symbol') == entity.symbol
                      and str((card.get('data') or {}).get('price')) == str(quote.data['price'])
                      and (card.get('data') or {}).get('changePct') == quote.data['change_pct']] if text else [], 'metadata': metadata,
            '_resolved_result': resolved, '_effective_query': effective}
