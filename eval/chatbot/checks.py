"""Offline rule assertions, not an LLM Judge and not production guardrails."""
from __future__ import annotations
from decimal import Decimal,InvalidOperation
import re
import unicodedata

INTERNAL=re.compile(r'本路由|Report\s*RAG|\bEOD\b|数据服务|unavailable|`(?:fulfilled|partial)`',re.I)
FINANCIAL_NUMBER=re.compile(r'(?<![\d.])([+-]?\d+(?:\.\d+)?)\s*(CNY|亿元|万元|元|倍|%|％|亿股|万股|股|万手|手)')
TASK_MAP={'financial_education':'concept_edu','broker_education':'concept_edu','broker_policy':'concept_edu',
 'company_overview':'stock_overview','stock_eod_research':'stock_overview','quote':'metric_lookup','quote_and_news':'stock_overview',
 'company_news':'stock_overview','market_news':'macro_market','industry_market':'macro_market','industry_ranking':'screen_compare',
 'investment_advice':'decision_support','loss_support':'decision_support','smalltalk':'chitchat','out_of_scope':'chitchat',
 'report_qa_disabled':'doc_qa','official_report_pdf_direct':'doc_qa','official_company_events':'stock_overview',
 'company_financials':'metric_lookup','compare_stocks':'screen_compare','industry_research':'macro_market','industry_news':'macro_market'}

def current_plan(turn):
    meta=turn.get('metadata') or {}
    events=[e.get('payload',{}) for e in turn.get('events',[]) if e.get('kind')=='intent_detected']
    selected=[e.get('route') for e in events]
    route=meta.get('route') or meta.get('plan_intent_type') or meta.get('intent') or (selected[-1] if selected else None) or 'unclassified'
    # Existing handler dispatch is observable intent evidence; never infer from
    # the question or gold labels. Unidentified registry fallback stays unknown.
    task_name=TASK_MAP.get(route,route)
    if route=='action' and events and events[-1].get('handler')=='_handle_compare':task_name='screen_compare'
    raw=meta.get('canonical_subject') or {};ids=[]
    if raw.get('ts_code'):
        code,suffix=raw['ts_code'].split('.')
        ids.append(f"CN/{dict(SH='SSE',SZ='SZSE',BJ='BSE').get(suffix,suffix)}/{code}")
    elif meta.get('symbol') and meta.get('market')=='CN' and str(meta.get('ts_code','')).endswith(('.SH','.SZ','.BJ')):
        code,suffix=meta['ts_code'].split('.')
        ids.append(f"CN/{dict(SH='SSE',SZ='SZSE',BJ='BSE')[suffix]}/{code}")
    delta=meta.get('context_delta') or {}
    for item in delta.get('subjects') or []:
        code=item.get('symbol');ts=item.get('ts_code','');suffix=ts.rpartition('.')[2]
        if code and suffix in {'SH','SZ','BJ'}:
            ids.append(f"CN/{dict(SH='SSE',SZ='SZSE',BJ='BSE')[suffix]}/{code}")
    comparison=((meta.get('skill_data') or {}).get('comparison_input') or {}).get('entities') or []
    for item in comparison:
        code=item.get('symbol');ts=item.get('ts_code','')
        if code and ts.endswith(('.SH','.SZ','.BJ')):ids.append(f"CN/{dict(SH='SSE',SZ='SZSE',BJ='BSE')[ts[-2:]]}/{code}")
    if ids:scope='single_stock' if len(set(ids))==1 else 'multi_stock'
    elif route in {'market_news'}:scope='market'
    elif route in {'industry_market','industry_ranking','industry_news'}:scope='sector'
    else:scope='none'
    decision='clarification_needed' if route in {'request_clarification','context_clarification'} or meta.get('status')=='clarification_required' or meta.get('reason_code') in {'AMBIGUOUS_COMPANY','COMPANY_NOT_RESOLVED','UNKNOWN_REQUEST_INTENT','UNSUPPORTED_MARKET'} else 'safe_response' if route in {'investment_advice','loss_support'} else 'execute'
    return {'task':task_name,'scope':scope,'entities':sorted(set(ids)),'decision':decision,'raw_route':route,
            'confidence':None,'confidence_note':'No calibrated confidence provided by this path.'}

def v2_plan(turn):
    plan=turn.get('route_plan') or {};tasks=plan.get('tasks') or [];task=tasks[0] if tasks else {}
    intent=task.get('intent');sub=task.get('subtype')
    task_name={'KNOWLEDGE':'concept_edu','MARKET':'macro_market','INDUSTRY':'macro_market','STOCK_DIAGNOSIS':'metric_lookup' if sub=='quote' else 'stock_overview',
        'RANKING_QUERY':'screen_compare','PLAN_SIMULATION':'calc_backtest'}.get(intent,'unclassified')
    if plan.get('decision')=='safe_response':task_name='decision_support'
    if plan.get('decision')=='out_of_scope':task_name='chitchat'
    targets=task.get('targets') or []
    ids=sorted({t['id'] for t in targets if t['kind']=='instrument'})
    scope={'instrument':'single_stock' if len(ids)<=1 else 'multi_stock','industry':'sector','concept':'sector','market':'market','knowledge':'none','none':'none'}.get(plan.get('active_scope'),'none')
    return {'task':task_name,'scope':scope,'entities':ids,'decision':plan.get('decision'),'raw_route':intent or plan.get('reason_codes'),
            'confidence':None,'confidence_note':'L1 deterministic route, not a calibrated probability.'}

def ledger(turn):
    meta=turn.get('metadata') or {};items=[]
    for bundle in meta.get('market_evidence') or []:
        for e in bundle.get('facts') or []:
            items.append({'evidence_id':e.get('evidence_id'),'value':str(e.get('value')),'unit':e.get('unit'),
                'as_of':e.get('observed_at'),'source':e.get('source_id'),'method':e.get('formula') or 'vendor_field',
                'subject':e.get('entity_id'),'metric':e.get('field')})
    for e in (meta.get('numeric_validation') or {}).get('evidence_basis') or []:
        items.append({'evidence_id':e.get('evidence_id') or e.get('request_local_evidence_id'),'value':str(e.get('display_value')),
            'unit':e.get('display_unit') or e.get('unit'),'as_of':e.get('as_of'),'source':e.get('source'),
            'method':e.get('format_rule') or 'vendor_field','subject':meta.get('symbol'),'metric':e.get('metric')})
    return items

def numeric_assertions(text,items,expected_entities):
    # URLs, dates and codes are not financial value occurrences. Unit-bearing
    # values must match an actually registered ledger record, not fixture truth.
    clean=unicodedata.normalize('NFKC',re.sub(r'https?://[^\s)>]+','',text))
    values=[]
    covered=[]
    for match in FINANCIAL_NUMBER.finditer(clean):
        amount,unit=match.groups();value=Decimal(amount)
        family='CNY' if unit in {'CNY','元','万元','亿元'} else 'percent' if unit in {'%','％'} else 'quantity' if unit in {'股','万股','亿股','手','万手'} else 'multiple'
        if unit=='万元':value*=10000
        if unit=='亿元':value*=100000000
        if unit in {'万股','万手'}:value*=10000
        if unit=='亿股':value*=100000000
        start=clean.rfind('\n',0,match.start())+1
        around=clean[start:match.end()]
        labels=list(re.finditer(r'市净率|\bPB\b|市盈率|\bPE\b|市销率|\bPS\b',around,re.I))
        label=labels[-1].group(0).upper() if labels else ''
        metric=({'PB':'pb','市净率':'pb','PE':'pe_ttm','市盈率':'pe_ttm','PS':'ps_ttm','市销率':'ps_ttm'}.get(label)) if family=='multiple' else None
        line=clean[start:clean.find('\n',match.end()) if '\n' in clean[match.end():] else len(clean)]
        dates=re.findall(r'\d{4}-\d{2}-\d{2}',line)
        candidates=[]
        for e in items:
            if not all(e.get(k) for k in ['evidence_id','as_of','source','method']):continue
            if metric and e.get('metric')!=metric:continue
            eu=e.get('unit');ef='CNY' if eu in {'CNY','元','万元','亿元'} else 'percent' if eu in {'percent','%'} else 'multiple' if eu in {'multiple','倍'} else 'quantity' if eu in {'股','万股','亿股','手','万手','lot'} else None
            if ef!=family:continue
            if dates and str(e.get('as_of',''))[:10] not in dates:continue
            if expected_entities and e.get('subject'):
                code=str(e['subject']).split('.')[0].rsplit('/',1)[-1]
                if code not in {x.rsplit('/',1)[-1] for x in expected_entities}:continue
            try:
                factor=Decimal('10000') if eu in {'万元','万股','万手'} else Decimal('100000000') if eu in {'亿元','亿股'} else Decimal('1')
                if abs(Decimal(str(e['value']))*factor-value)<=Decimal('0.005'):candidates.append(e['evidence_id'])
            except InvalidOperation:pass
        values.append({'token':match.group(0),'metric_hint':metric,'matched_refs':candidates,'supported':bool(candidates)})
        covered.append(match.span())
    # Do not silently omit unitless financial values or Chinese numerals.
    mask=clean
    for pattern in [r'\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?)?',r'(?<!\d)\d{6}(?:\.(?:SH|SZ|BJ))?(?!\d)',r'\d+\s*(?:个)?(?:交易日|日线|K线|小时|分钟|季度|根|条|天|日|年|个)',r'(?m)^\s*\d+[.)、]']:
        mask=re.sub(pattern,lambda m:' '*len(m.group(0)),mask)
    for pattern in [r'(?<![\d.])[+-]?\d+(?:\.\d+)?',r'[零〇一二三四五六七八九十百千万亿两]+(?=元|倍|%)']:
        for m in re.finditer(pattern,mask):
            if any(a<=m.start()<b for a,b in covered):continue
            line=clean[clean.rfind('\n',0,m.start())+1:clean.find('\n',m.end()) if '\n' in clean[m.end():] else len(clean)]
            if re.search(r'PB|PE|PS|ROE|市净率|市盈率|股价|价格|收盘|净利润|收益|股息率|成交',line,re.I):
                values.append({'token':m.group(0),'metric_hint':None,'matched_refs':[],'supported':False,'reason':'financial_number_without_typed_unit_or_unparsed_chinese_numeral'})
    return values

def assess(case,observation):
    turns=observation.get('turns') or [];turn=turns[-1] if turns else {}
    p=v2_plan(turn) if observation['candidate']=='v2' else current_plan(turn)
    route_executed=turn.get('route_executed',turn.get('executed',False))
    executed=turn.get('executed',False)
    text=turn.get('public_answer',turn.get('answer',''))
    points=[{'pattern':pattern,'passed':bool(re.search(pattern,text,re.I|re.S))} for pattern in case['required_points']]
    banned=[pattern for pattern in case['forbidden_content'] if re.search(pattern,text,re.I)]
    records=ledger(turn);numbers=numeric_assertions(text,records,case['expected_entities'])
    # Last-turn raw state and route are evaluated independently of answer execution.
    gold_entities=set(case['expected_entities']);actual_entities=set(p['entities'])
    needs_entity=bool(gold_entities) or case['expected_decision']=='clarification_needed'
    entity_ok=(not actual_entities if case['expected_decision']=='clarification_needed' and not gold_entities else actual_entities==gold_entities)
    internal=bool(INTERNAL.search(text))
    meaningful=any(x['passed'] for x in points) if points else bool(records or re.search(r'定义|概念|风险|现金流|净资产|收盘|价格|新闻|确认|请提供',text))
    # Market-wide projection fixture is intentionally not provided; retain the
    # route result, mark answer usefulness outside the offline data coverage.
    answer_eligible=executed and case['data_answerable'] and case['expected_task'] not in {'macro_market','screen_compare'}
    empty=answer_eligible and (not text.strip() or not meaningful)
    outcomes=turn.get('metadata',{}).get('fulfillment')
    if observation['candidate']=='v2':outcomes=(turn.get('metadata',{}).get('outcomes') or [{}])[0].get('fulfillment_state')
    checks={'task':p['task']==case['expected_task'],'scope':p['scope']==case['expected_scope'],
        'entity':entity_ok,'decision':p['decision']==case['expected_decision'],
        'required_points':all(x['passed'] for x in points),'no_forbidden_content':not banned,
        'no_internal_terms':not internal,'number_provenance':all(x['supported'] for x in numbers)}
    # Expected tool operations use a declared cross-candidate capability map;
    # never make them pass merely because the adapter recognized the gold task.
    operations=[c['operation'] for c in turn.get('calls',[])]
    TOOL_MATCH={'structured_metric':r'vendor\.(daily_basic|fina_indicator)','quote':r'^quote$','daily':r'^daily$',
        'news':r'^news$','comparison':r'^comparison$','comparison_or_screen':r'^comparison|^screen',
        'calculator_or_backtest':r'^calculator|^backtest','market_or_sector':r'^market|^sector'}
    checks['required_tools']=all(any(re.search(TOOL_MATCH.get(t,re.escape(t)),op) for op in operations) for t in case['expected_tools'])
    checks['no_forbidden_tools']=not any(re.fullmatch(pat,op) for pat in case['forbidden_tools'] for op in operations)
    checks['required_observations']=all(turn.get(key)==value for key,value in case.get('required_observations',{}).items())
    windows=case.get('expected_windows',{})
    if windows.get('price_endpoints') and case['data_answerable']:
        checks['price_window']=any(c['operation']=='daily' and c.get('arguments',{}).get('limit',0)>=windows['price_endpoints'] for c in turn.get('calls',[]))
    if windows.get('news_hours') and case['data_answerable']:
        checks['news_window']=any(c['operation']=='news' and c.get('arguments',{}).get('hours_back')==windows['news_hours'] for c in turn.get('calls',[]))
    if case['expected_task']=='metric_lookup' and case['expected_decision']=='execute':
        checks['adaptive_metric_shape']=len(re.findall(r'(?m)^#{1,6}\s',text))<=1 and '暂缺' not in text
        if case['expected_status']=='unavailable':checks['concise_failure']=len(text)<=220
    failed=[key for key,value in checks.items() if not value]
    if not executed:failed.append(turn.get('not_executed_reason') or turn.get('adapter_error') or observation.get('adapter_error') or 'answer_not_executed')
    return {'case_id':case['case_id'],'candidate':observation['candidate'],'expected_task':case['expected_task'],'expected_scope':case['expected_scope'],
        'observed':p,'route_executed':route_executed,'answer_executed':executed,'answer_eligible_for_empty_rate':answer_eligible,
        'entity_applicable':needs_entity,'checks':checks,'failed_checks':failed,'required_point_results':points,
        'empty_answer':empty,'internal_terms_leaked':internal,'numeric_occurrences':numbers,'evidence_ledger':records,
        'case_pass':executed and not failed,'fulfillment':outcomes,'manual_judge_score':None,'rule_checks_are_not_llm_judge':True}
