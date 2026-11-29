"""Issuer-independent financial education, before entity or live-data routing."""
from __future__ import annotations

import re
import unicodedata

_SOURCE = 'https://www.csrc.gov.cn/gansu/c105495/c1306420/content.shtml'
_MANUAL = 'https://investor.sse.org.cn/institute/bookshelf/manualseriesbook/P020190322685818724112.pdf'
_CONCEPTS = {
    'price': (r'(?:stock\s+|share\s+)?price|股价|每股价格',
              '股价是股票每股的市场报价或成交价格，必须同时看证券、币种和行情时点。'
              '看到的报价不保证是下一笔委托的成交价，收盘价也不等于当前可成交价格；查询具体股价需要证券名称或代码。',
              'A share price is a market quote or traded price per share. Check the security, currency and timestamp. '
              'A displayed quote does not guarantee the execution price of the next order, and a closing price is not a live executable quote.',
              'https://www.investor.gov/introduction-investing/general-resources/news-alerts/alerts-bulletins/investor-bulletins-14'),
    'pe': (r'P\s*/?\s*E(?:[\s-]*(?:\(\s*TTM\s*\)|TTM))?|市盈率',
           'PE（市盈率）是股价与每股收益的比值：**PE = 每股价格 ÷ 每股收益**，单位为倍。'
           '例如股价 20 元、年度每股收益 2 元，PE 就是 10 倍；这只是算式示例。'
           '静态 PE 使用已披露年报收益，PE(TTM) 使用最近四个季度收益。'
           '它不代表保证回本的年数，也不能仅凭越低就判断越值得买；亏损、一次性收益和行业差异都会影响解释。',
           'PE (price-to-earnings) = share price / earnings per share, expressed as a multiple. '
           'A hypothetical price of CNY 20 and annual EPS of CNY 2 give 10x. '
           'Trailing PE uses the last four quarters; annual PE uses reported annual earnings. '
           'PE is not a guaranteed payback period. Losses, exceptional income and industry differences limit comparisons.', _SOURCE),
    'pb': (r'P/?B|市净率',
           'PB（市净率）= **每股价格 ÷ 每股净资产**，单位为倍，反映市场价格相对于账面净资产的水平。'
           '低 PB 不自动表示低估，还要考虑资产质量、盈利能力和行业差异；净资产为负时通常缺乏可比意义。',
           'PB (price-to-book) = share price / book value per share. '
           'A low PB does not establish undervaluation: asset quality, profitability and industry differences matter. '
           'Negative equity limits its usefulness.', _SOURCE),
    'roe': (r'ROE|净资产收益率',
            'ROE（净资产收益率）衡量净利润相对于股东权益的水平，常用简化公式是 **净利润 ÷ 平均股东权益**。'
            '具体披露还要区分加权平均、年化、扣非和归属口径；高 ROE 也可能受较高杠杆或较低净资产影响。',
            'ROE (return on equity) relates profit to shareholder equity. A simplified formula is net profit / average equity. '
            'Check weighted, annualized and attribution definitions; leverage or a small equity base can raise ROE.', _MANUAL),
    'eps': (r'EPS|每股收益',
            'EPS（每股收益）是每股普通股对应的盈利。基本每股收益通常以归属于普通股股东的当期净利润，'
            '除以发行在外普通股的加权平均数计算。比较时须区分基本、稀释、单季和累计口径。',
            'EPS (earnings per share) expresses profit per ordinary share. Basic EPS uses profit attributable to ordinary '
            'shareholders and weighted-average ordinary shares. Distinguish basic, diluted, quarterly and year-to-date EPS.', _MANUAL),
}
_TERMS = re.compile('|'.join(
    f'(?P<{key}>(?<![A-Za-z0-9])(?:{row[0]})(?![A-Za-z0-9]))'
    for key, row in _CONCEPTS.items()
), re.I)
_INTENT = re.compile(r'是什么|什么是|什么叫|含义|意思|定义|解释|介绍|理解|计算|怎么算|怎么用|区别|越低越好|越高越好|what\s+(?:is|are)|explain|meaning|calculate|difference', re.I)
_GRAMMAR = re.compile(r'请问|请|帮我|一下|什么是|什么叫|是什么|什么意思|是什么意思|含义|意思|定义|解释|介绍|怎么理解|如何理解|怎么计算|如何计算|怎么算|怎么用|有什么区别|的区别|区别|是不是越低越好|是不是越高越好|和|与|以及|的|是|吗|呢|what\s+(?:is|are)|explain|meaning\s+of|how\s+to\s+calculate|difference\s+between|and|versus|vs\.?', re.I)
_EDUCATION_FILLERS = re.compile(r'股票|指标|数值|值|怎么看|如何看|计算|如何|怎么|通俗|简单|详细|讲解|一下|一下子', re.I)


def _education_residual(text: str, topics: re.Pattern[str]) -> str:
    """Unknown subject/time words must survive; a finance acronym is not an intent."""
    text = topics.sub(' ', text)
    text = _GRAMMAR.sub('', text)
    text = _EDUCATION_FILLERS.sub('', text)
    return re.sub(r'[\s?!？！，,。.、:：;；()（）/]', '', text)


def financial_concept_answer(question: str, *, english: bool = False) -> dict | None:
    text = unicodedata.normalize('NFKC', question).strip()
    terms = list(_TERMS.finditer(text))
    if not terms:
        return None
    # A generic metric misconception is education even when it contains “买”.
    # Match the whole remainder: issuer names, codes, holdings and instructions
    # must survive and continue to their own safety/data routes.
    remainder = _TERMS.sub('', text)
    remainder = re.sub(r'请问|请|那|的|[\s?？!！。,.，]', '', remainder)
    heuristic = bool(all(match.lastgroup in {'pe', 'pb', 'roe'} for match in terms)
                     and re.fullmatch(r'(?:是不是|是否)?(?:越低越好|越高越好|(?:低|高)(?:就一定|就必然|一定|必然|就)?(?:值得买|值得投资|便宜|低估|高估))(?:吗|么|呢)?', remainder))
    if not _INTENT.search(text) and not heuristic:
        return None
    # Full residual matching keeps company names, identifiers, time filters,
    # pronouns and live-value requests on their existing research routes.
    if not heuristic and _education_residual(text, _TERMS):
        return None
    keys = list(dict.fromkeys(match.lastgroup for match in terms))
    bodies = [_CONCEPTS[key][2 if english else 1] for key in keys]
    if heuristic:
        bodies.insert(0, 'Not necessarily. A single metric cannot establish an investment decision.' if english
                      else '**不一定。单一估值或盈利指标不能直接证明股票值得买。**')
    sources = list(dict.fromkeys(_CONCEPTS[key][3] for key in keys))
    links = '\n'.join(f'- [{"Investor education" if english else "投资者教育资料"}]({url})' for url in sources)
    return {'answer': '\n\n'.join(bodies) + '\n\n' + links,
            'concepts': keys, 'sources': [{'source_name': 'CSRC / SSE', 'source_url': url} for url in sources]}

# Route a class of educational questions, rather than a list of preset prompts.
_EDUCATION_TOPIC = re.compile(
    r'市盈率|市净率|净资产收益率|每股收益|现金流(?:量表)?|资产负债表|利润表|归母净利润|扣非净利润|盈利能力|财务状况|毛利率|净利率|换手率|成交量|市值|股息率|除权|除息|分红|涨跌停|K线|均线|'
    r'(?<![A-Za-z0-9])(?:MACD|RSI|ETF|TTM|P\s*/?\s*E|P/?B|ROE|EPS)(?![A-Za-z0-9])|'
    r'(?:单季|累计)(?:和|与|及)(?:单季|累计)', re.I)
_EDUCATION_CUE = re.compile(r'什么是|什么叫|是什么|什么意思|解释|介绍|怎么理解|怎么看|怎么算|怎么计算|区别|what\s+(?:is|are)|explain', re.I)


def is_financial_education_question(question: str) -> bool:
    text = unicodedata.normalize('NFKC', question)
    if financial_concept_answer(text) is not None:
        return True
    return bool(_EDUCATION_TOPIC.search(text) and _EDUCATION_CUE.search(text)
                and not _education_residual(text, _EDUCATION_TOPIC))


async def explain_financial_education(question: str, *, english: bool = False) -> dict:
    """Known definitions have reviewed references; other concepts use labelled model knowledge.

    This path never presents model knowledge as issuer-specific or live evidence.
    It does not fabricate reference links for text the system has not retrieved.
    """
    import asyncio
    from app.core.config import settings
    from app.llm.factory import get_llm_client
    if known := financial_concept_answer(question, english=english):
        return {**known, 'knowledge_basis': 'reviewed_investor_education'}
    language = 'English' if english else '简体中文'
    messages = [
        {'role': 'system', 'content': f'你是面向A股初学者的金融教育助理。请用{language}解释概念、公式、适用范围和常见误区。'
         '这是金融通识解释，不是具体公司的数据查询。不得输出任何公司的实际行情、财务数据、新闻或买卖结论；'
         '不得猜测实时信息，不得编造引用、网址或来源。不要给具体金额、年份或股票代码的例子。'
         '如问题需要具体证券和实时数据，应明确说明需要查询哪类数据。回答控制在500字以内。'},
        {'role': 'user', 'content': question},
    ]
    try:
        async with asyncio.timeout(18):
            answer = await get_llm_client(settings.llm_provider).achat_flash(messages, temperature=0.2)
        if not isinstance(answer, str) or not answer.strip() or re.search(r'https?://|[0-9]{6}|\b20[0-9]{2}\b', answer):
            raise ValueError('Unscoped education answer')
        label = 'General financial knowledge; no live or company-specific data.' if english else '金融通识解释；未查询特定公司的实时或财务数据。'
        return {'answer': answer[:3000].strip() + '\n\n' + label, 'sources': [], 'concepts': [],
                'knowledge_basis': 'model_general_knowledge'}
    except Exception:
        return {'answer': '概念解释服务暂时未能完成，请稍后重试；也可以先询问 PE、PB、ROE 或每股收益。',
                'sources': [], 'concepts': [], 'knowledge_basis': 'unavailable', 'unavailable': True}
