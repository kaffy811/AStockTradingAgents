"""Runtime adapter for operator-configured, reviewed brokerage rule documents."""
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo
import unicodedata
import logging
from functools import lru_cache
from threading import RLock

from app.core.config import settings
from app.services.broker_policy_retrieval import PolicyDocument, PolicyIndex, PolicyScope, policy_context_payload
from app.services.chat_company_news import markdown_label

_CORPUS_LOCK = RLock()
log = logging.getLogger(__name__)


@lru_cache(maxsize=2)
def _load_corpus(raw: bytes) -> tuple[PolicyIndex, dict]:
    # Content-addressed cache: even a same-size rewrite with restored file mtime
    # cannot keep a superseded policy index alive. Do not cache query answers.
    corpus = json.loads(raw)
    rows = corpus['documents']
    if not isinstance(rows, list) or len(rows) > 1000:
        raise ValueError('INVALID_CORPUS')
    docs = [PolicyDocument.model_validate(row) for row in rows]
    return PolicyIndex(docs, {key:set(value) for key,value in corpus['allowed_hosts'].items()}), corpus['institution_aliases']


def answer_broker_policy(question: str, *, language: str = 'zh-CN') -> dict:
    question = unicodedata.normalize('NFKC', question)
    path = settings.broker_policy_corpus_path
    if not path:
        return {'answer': '当前尚未接入券商官方规则库，无法核实具体费率、交易权限或办理步骤。'
                '请在所用券商的官方帮助中心核对。你也可以提供规则原文，我可以帮你解释条件；原文是否最新仍需向券商确认。',
                'fulfillment': 'unavailable', 'reason_code': 'BROKER_POLICY_NOT_CONFIGURED', 'handoff_available': False}
    try:
        file = Path(path)
        if file.stat().st_size > 5_000_000:
            raise ValueError('CORPUS_TOO_LARGE')
        raw = file.read_bytes()
        if len(raw) > 5_000_000:
            raise ValueError('CORPUS_TOO_LARGE')
        with _CORPUS_LOCK:
            index, aliases = _load_corpus(raw)
        institutions = {identifier for alias, identifier in aliases.items()
                        if len(alias) >= 2 and any(not re.search(r'不是|并非|不要用', question[max(0, m.start()-4):m.start()])
                                                  for m in re.finditer(re.escape(alias), question, re.I))}
        markets = {market for market, pattern in [('CN', r'A股|沪深|中国内地'), ('HK', r'港股|香港'), ('US', r'美股|美国')]
                   if re.search(pattern, question, re.I)}
        products = {product for product, pattern in [('margin', r'融资|融券|保证金|强平|margin'), ('options', r'期权|行权|option|exercise'),
                    ('funding', r'出金|入金|转出|转入|出入金|deposit|withdraw')]
                    if re.search(pattern, question, re.I)} or {'equity'}
        audiences = {audience for audience in {c.document.audience for c in index.chunks} if audience in question}
        if len(institutions) != 1 or len(markets) != 1 or len(products) != 1 or len(audiences) != 1:
            return {'answer': '请确认券商、交易市场、产品及账户类别（例如现金或融资账户）。'
                    '规则可能随开户地区和账户类型变化，不能套用其他券商或账户的条款。',
                    'status': 'clarification_required', 'fulfillment': 'unavailable', 'reason_code': 'POLICY_SCOPE_REQUIRED'}
        dates = re.findall(r'(?<!\d)(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})日?', question)
        cutoff = datetime.now(timezone.utc)
        if len(dates) > 1 or (not dates and re.search(r'去年|昨天|当时|以前|上个月|明天|未来', question)):
            return {'answer':'请指定规则适用的一个明确日期，不能将当前规则替代历史版本或未生效版本。',
                    'status':'clarification_required','fulfillment':'unavailable','reason_code':'POLICY_DATE_REQUIRED'}
        if dates:
            year, month, day = map(int, dates[0])
            cutoff = datetime(year, month, day, 23, 59, 59, tzinfo=ZoneInfo('Asia/Shanghai'))
            if cutoff.date() == datetime.now(ZoneInfo('Asia/Shanghai')).date():
                cutoff = datetime.now(timezone.utc)
            if cutoff > datetime.now(timezone.utc):
                return {'answer':'本次只核对已可得、已生效的规则。请确认过去日期；未生效规则不能作为当前适用依据。',
                        'status':'clarification_required','fulfillment':'unavailable','reason_code':'POLICY_DATE_REQUIRED'}
        scope = PolicyScope(tenant_id=settings.broker_policy_tenant_id, institution=institutions.pop(), market=markets.pop(),
                            product=products.pop(), audience=audiences.pop(), language=language,
                            as_of=cutoff)
        result = index.search(question, scope)
        log.info('broker_policy_retrieved institution=%s market=%s product=%s hits=%d status=%s mode=%s',
                 scope.institution, scope.market, scope.product, len(result['hits']), result['fulfillment'], result['retrieval_mode'])
        evidence = policy_context_payload(result)
        if not evidence:
            return {'answer': '当前适用的已审核规则中没有找到能回答本问题的条款；不能用其他地区、账户或旧版本的规则代替。'
                    '请通过该券商官方客服核对。本产品未接入人工转接，尚未创建任何工单。',
                    'fulfillment': 'unavailable', 'reason_code': 'POLICY_EVIDENCE_MISSING', 'handoff_available': False}
        lines = ['以下为匹配范围内的规则原文摘录：']
        for number, chunk in enumerate(result['hits'], 1):
            lines += [f"**[{number}] {markdown_label(chunk.document.title)} · {markdown_label(chunk.heading)}**",
                      '\n'.join('> ' + markdown_label(line) for line in chunk.text.splitlines()),
                      f"适用：{markdown_label(scope.institution)} / {scope.market} / {scope.product} / {markdown_label(scope.audience)}；"
                      f"版本 {chunk.document.revision}，生效于 {chunk.document.effective_from.date().isoformat()}。"
                      f"[官方原文](<{chunk.document.source_url}>)"]
        if result['missing_topics']:
            lines.append('本次只找到部分条款，其余问题仍需向券商核对，不能将缺失费用视为免费。')
        return {'answer': '\n\n'.join(lines), 'fulfillment': result['fulfillment'],
                'reason_code': 'POLICY_PARTIAL' if result['fulfillment'] == 'partial' else None,
                'as_of': scope.as_of.isoformat(), 'coverage': 'broker_policy', 'policy_evidence': evidence,
                'policy_scope': scope.model_dump(mode='json'),
                'sources': [{'source_name': chunk.document.institution, 'source_url': chunk.document.source_url} for chunk in result['hits']],
                'retrieval_mode': result['retrieval_mode']}
    except Exception as exc:
        log.warning('broker_policy_failed error_class=%s', type(exc).__name__)
        # A malformed/untrusted corpus must not fall back to a different index.
        return {'answer': '规则资料暂时不可用，请通过券商官方帮助中心核对；本次未查询账户、执行交易或创建工单。',
                'fulfillment': 'unavailable', 'reason_code': 'POLICY_INDEX_UNAVAILABLE', 'handoff_available': False}
