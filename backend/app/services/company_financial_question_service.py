"""Route natural company earnings questions through the verified report pipeline."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import re
from zoneinfo import ZoneInfo

from app.services.report_period import parse_report_period, canonical_report_type

_PROFIT = re.compile(r'赚钱(?:了?没|了吗|吗|没有)|赚不赚钱|赚了多少钱|盈利(?:了?没|了吗|吗|没有)|是否盈利|有没有(?:赚|盈利)|是赚是亏|赚还是亏|亏钱(?:了?没|了吗|吗)|亏损(?:了?没|了吗|吗)', re.I)
_FINANCIAL = re.compile(r'营业总?收入|营收|归母净利润|扣非.*净利润|净利润|经营(?:活动)?(?:产生的)?现金流|每股收益|业绩|财务状况|财务表现|盈利情况|盈利表现|盈利能力|经营状况|经营表现|经营情况|财报.{0,8}(?:分析|表现|怎么样|解读)|分析.{0,8}财报')

def is_company_financial_question(question: str) -> bool:
    if not _PROFIT.search(question) and re.search(r"财报|年报|半年报|季报|报告|report[_ ]?id", question, re.I):
        return False  # Explicit report questions keep their existing pinned-report path.
    # A holding's gain and future prices are not the company's reported profit.
    return bool((_PROFIT.search(question) or _FINANCIAL.search(question))
                and not re.search(r'买入|卖出|持仓|股价|明年|未来|预计|预测|目标价|对比|比较|相比', question))


def _unavailable(message: str, code: str, *, clarification: bool = False) -> dict:
    return {'answer': message, 'fulfillment': 'unavailable', 'status': 'clarification_required' if clarification else 'failed',
            'error_code': code, 'report_facts': [], 'source_chunks': []}


async def answer_company_financial_question(question, db, user_id, *, session_id=None, output_language='zh-CN') -> dict:
    from app.core.report_qa_access import report_qa_enabled, disabled_result
    if not report_qa_enabled():
        return disabled_result()
    from app.services.security_entity_resolver import security_entity_resolver
    from app.agent.report_context import list_report_selections
    from app.services.research_availability import document_available_at
    from app.services.report_chat_status import get_report_chat_status
    from app.routers.company_v2_report_rag import prepare_company_report
    from app.services.report_generation_budget import generate_report_answer

    entity = await security_entity_resolver.resolve_one(db, question, market_hint='CN', min_confidence=0.82)
    if entity is None:
        return _unavailable('请补充或确认 A 股公司名称、六位代码，我会查询对应公司的正式披露。', 'FINANCIAL_SUBJECT_UNRESOLVED', clarification=True)
    cutoff = datetime.now(timezone.utc)
    local_year = cutoff.astimezone(ZoneInfo('Asia/Shanghai')).year
    year_text = re.sub('今年|本年', str(local_year)+'年', question)
    year_text = re.sub('去年', str(local_year-1)+'年', year_text)
    period = parse_report_period(year_text)
    if period.conflict:
        return _unavailable('问题包含多个报告期，请先指定一个期间，例如今年最新已披露的累计利润。', 'FINANCIAL_PERIOD_CONFLICT', clarification=True)
    reports = await list_report_selections(db, market='CN', symbol=entity.symbol)
    eligible = [r for r in reports if period.matches(r.report_year, r.report_type, r.period_end, report_id=r.report_id)
                and (available := document_available_at(r.metadata(), r.disclosure_date, 'CN')) is not None and available <= cutoff]
    if not eligible:
        return _unavailable('尚未找到所问期间可核验的正式财报，无法判断该期间是否盈利。可指定其他已披露报告期，或先到公司页重新获取报告。', 'FINANCIAL_REPORT_UNAVAILABLE')
    report = eligible[0]
    readiness = await get_report_chat_status(db, entity.symbol, cutoff, report_id=report.report_id)
    if readiness['status'] != 'ready':
        prepared = await prepare_company_report('CN', entity.symbol, report.report_id, db)
        if prepared.status_code != 200:
            return _unavailable('已找到正式财报，但原件或文本准备尚未完成，请到公司页重试准备；这不代表公司没有盈利。', 'FINANCIAL_REPORT_PREPARATION_FAILED')
    profit_question = bool(_PROFIT.search(question))
    from app.services.report_fact_publication import requested_metrics
    metrics = requested_metrics(question)
    canonical_question = f'{report.report_year}年最新已披露财报的归母净利润是多少？' if profit_question else question
    # For broad report requests, collect the supported core metrics rather than silently requesting nothing.
    if not profit_question and not metrics:
        canonical_question = f'{report.report_year}年最新已披露财报的营业收入、归母净利润、经营活动现金流量净额是多少？'
    admission, result = await generate_report_answer(str(user_id), market='CN', symbol=entity.symbol,
        question=canonical_question, db=db, report_id=report.report_id,
        session_id=str(session_id) if session_id else None, use_memory=False)
    if not admission.allowed or result is None:
        return _unavailable('财报问答服务当前繁忙或请求达到限制，请稍后重试。', 'FINANCIAL_GENERATION_UNAVAILABLE')
    facts = result.get('report_facts') or []
    if not facts:
        return {**result, 'fulfillment': 'unavailable', 'status': 'failed',
                'answer': '已找到所选财报，但尚未从原件中核验出所问指标的数值、期间和单位。不能据此判断公司未盈利。请打开原表核对或重试。'}
    name = entity.short_name or entity.full_name or entity.symbol
    answer = f'截至 **{report.period_end}**，{name}最新可核验的披露为《{report.title}》。\n\n'
    if profit_question:
        profit = next((f for f in facts if f['metric'] == 'parent_net_profit'), None)
        if profit:
            value = Decimal(str(profit['value']))
            answer += ('**该报告期实现归母净利润为正。**' if value > 0 else '**该报告期归母净利润为负，属于亏损。**' if value < 0 else '**该报告期归母净利润为零。**') + '\n\n'
    from app.services.report_fact_publication import ReportFact, render_fact
    for raw in facts:
        fact = ReportFact.model_validate(raw)
        answer += f'- {render_fact(fact)}（{fact.period_start or "期末"} 至 {fact.period_end}）。'
        for evidence in fact.evidence[:2]:
            url = f'/api/v1/stocks/CN/{entity.symbol}/reports/{evidence.report_id}/pdf/{evidence.pdf_sha256}.pdf#page={evidence.page_start}'
            answer += f' [原表第 {evidence.page_start} 页]({url})'
        answer += '\n'
    if canonical_report_type(report.report_type) != 'annual':
        answer += '\n这是已披露期间的数据，不能代表全年最终结果。'
    answer += '\n\n仅供研究参考，不构成投资建议。'
    return {**result, 'answer': answer, 'fulfillment': 'partial' if result.get('partial') else 'fulfilled',
            'status': 'partial_success' if result.get('partial') else 'completed',
            'market': 'CN', 'symbol': entity.symbol, 'ts_code': entity.ts_code, 'as_of': report.period_end}
