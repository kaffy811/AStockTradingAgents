"""Open phrasing -> bounded goal/scope/subject slots, without a model call.

The lexicon describes language acts, never a list of supported companies.
Subjects still require the security master and references require owned memory.
No similarity score grants a tool capability or supplies a financial fact.
"""
from dataclasses import dataclass
import re
import unicodedata


_NEWS = re.compile(r'新闻|消息|资讯|快讯|要闻|动态|新鲜事|news|headlines', re.I)
_OVERVIEW = re.compile(r'怎么样|怎样|如何|咋样|咋了|怎么了|什么情况|啥情况|什么状况|啥状况|还好[吗么]?|还行[吗么]?|近况|表现|看法|评价|怎么看|了解|介绍|聊聊|说说|看看|看下|瞅瞅|研究|分析|how.{0,12}doing|tell me about', re.I)
_TIME = re.compile(r'最近|近期|这段时间|这阵子|这几天|这两天|眼下|目前|现在|今天|今日|昨天|昨日|前天|明天|后天|未来|本周|这周|上周|下周|本月|这个月|上月|去年|最新|实时|刚刚|recent(?:ly)?|latest|current', re.I)
_WINDOW = re.compile(r'\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?|(?:最近|过去|近)\s*[\d一二三四五六七八九十两半百零]+\s*(?:个小时|小时|分钟|天|日|周|个月|月|年)')
_REQUEST = re.compile(r'请问|麻烦|帮我|给我|来[点些条]|提供|推荐|我想|我想要|想|请|一下|一些|一点|几条|几则|几篇|点|些|个|条|看看|看下|看一看|聊聊|说说|了解|介绍|有(?:什么|哪些|啥)|有什么|有没有|看|呢|吗|么|嘛|吧|啊|呀|再|那|please|give me|show me|some|any|tell me about', re.I)
_REFERENCE = re.compile(r'它|该股|这只(?:股票)?|这支(?:股票)?|这家公司|该公司|\b(?:it|its|this stock|that company)\b', re.I)
_GLOBAL = re.compile(r'A股|证券市场|金融市场|全市场|市场|大盘|盘面|财经|股市|股票|market|financial|finance', re.I)
_SPECIALIST = re.compile(r'财报|报告|年报|季报|营收|利润|现金流|估值|市盈率|市净率|PE|PB|ROE|EPS|为什么|为何|原因|涨跌|上涨|下跌|跳水|走势|K线|对比|比较|行业|板块|主题|概念|基金|ETF|期货|债券|期权', re.I)
_SOCIAL = re.compile(r'^(?:你好[呀啊]?|您好|嗨|在吗|在不在|你是谁|你能做什么|你能干啥|谢谢[你啦]?|多谢|hello|hi|thanks|thank you)[\s?？!！,，。.]*$', re.I)
_DISCOURSE = re.compile(r'^(?:请问|麻烦|帮我|请|(?:你|您)(?:觉得|认为)|在(?:你|您)看来|我想知道)[,，:：\s]*')


def _without_discourse_prefix(text: str) -> str:
    # Anchored wrappers are not security names. Preserve the original query for
    # primary master resolution; this is only the extracted subject fallback.
    for _ in range(6):
        cleaned = _DISCOURSE.sub('', text, count=1)
        if cleaned == text:
            break
        text = cleaned
    return text


@dataclass(frozen=True)
class QueryFrame:
    goal: str = 'unspecified'
    scope: str = 'unspecified'
    subject: str = ''
    reference_only: bool = False
    followup: bool = False


def understand_query(question: str) -> QueryFrame:
    text = unicodedata.normalize('NFKC', question).strip()
    if _SOCIAL.fullmatch(text):
        return QueryFrame(goal='social')
    text = re.sub(r'^(?:你好|您好|嗨)[,，:：!！\s]*', '', text)
    text = re.sub(r'^(?:能不能|能否|可不可以|可以|能)(?=给|帮|来|提供|推荐|看|说)', '', text)
    if re.fullmatch(r'(?:这个|那个|继续|展开说说|详细说说)(?:呢)?[?？。!！\s]*', text):
        return QueryFrame(followup=True)
    news, overview = bool(_NEWS.search(text)), bool(_OVERVIEW.search(text))
    reference = bool(_REFERENCE.search(text))
    residue = _NEWS.sub('', text)
    residue = _OVERVIEW.sub('', residue)
    residue = _WINDOW.sub('', residue)
    residue = _TIME.sub('', residue)
    residue = _without_discourse_prefix(residue)
    residue = _REFERENCE.sub('', residue)
    residue = _REQUEST.sub('', residue)
    residue = re.sub(r'[\s?？!！,，。.、:：;；]+', '', residue)
    if residue == '的':
        residue = ''
    # Strip possessive only after removing the complete intent phrase. Do not
    # remove the character 的 from a real brand such as 美的.
    if residue.endswith('的') and reference:
        residue = residue[:-1]
    global_scope = bool(_GLOBAL.search(text))
    global_residue = _GLOBAL.sub('', residue)
    followup = reference or bool(re.fullmatch(r'(?:那|再)?(?:新闻|消息|资讯|近况)?(?:呢|继续|展开说说|详细说说)[?？。!！\s]*', text))
    reference_only = reference and not residue
    if news:
        if re.search(r'行业|板块|主题', text) or global_residue in {'政策', '宏观', '经济'}:
            topic = re.sub(r'行业|板块|主题', '', global_residue)
            return QueryFrame('news', 'market', topic, False, followup)
        if not global_residue and (not reference or global_scope):
            return QueryFrame('news', 'market', '', False, followup)
        return QueryFrame('news', 'company', global_residue, reference_only, followup)
    if residue in {'这个', '那个', '继续'}:
        return QueryFrame(followup=True)
    if (overview or reference or re.fullmatch(r'.{2,24}呢[?？。\s]*', text)) and not _SPECIALIST.search(text) and not re.search(r'不知道|学习|入门|入手|方法|步骤|我想学|我学', text):
        return QueryFrame('overview', 'market' if global_scope and not global_residue else 'company', global_residue, reference_only, followup)
    # Bare identifiers and names can be grounded without a prescribed sentence.
    if re.fullmatch(r'[\u4e00-\u9fffA-Za-z0-9.*·&\-]{2,24}', text) and not _SPECIALIST.search(text):
        return QueryFrame(subject=text)
    return QueryFrame(subject=residue)


def general_question_response(question: str) -> str:
    """Useful bounded response when no defensible task/subject was resolved."""
    text = unicodedata.normalize('NFKC', question)
    if re.search(r'入门|入手|学习|学.{0,8}股票研究', text):
        return ('可以按四步入门，不必先选一只股票：\n\n'
                '1. 分清数据：报价、收盘价、报告期和消息发布时间不能混用。\n'
                '2. 理解指标：先看PE、PB、ROE分别回答什么问题，以及各自的局限。\n'
                '3. 练习核对：选一份公开资料，区分原文事实、计算结果和解释。\n'
                '4. 建立风险意识：考虑集中度、资金期限和不能承受的损失，不把历史上涨当成保证。\n\n'
                '可以先从一个指标开始，也可以直接用口语描述你看不懂的地方。')
    if re.search(r'市场|大盘|盘面|股市|宏观|经济|政策', text):
        return ('可以先从三个方面看市场：\n\n- 价格与成交：指数方向、成交活跃度及上涨家数。\n'
                '- 事件与预期：核对政策原文、发布时间及影响范围。\n'
                '- 风险：区分短期波动、流动性变化和已确认的经营事实。\n\n'
                '以上是观察框架，本次没有取得足以判断当前市场强弱的数据。你可以接着问市场消息、行业表现，或指定一个时间范围。')
    if re.search(r'行业|板块|主题|赛道', text):
        return ('行业问题可以从景气度、需求与供给、盈利质量和估值差异拆开看；价格走强本身不能证明景气改善。'
                '本次尚未取得该主题的具体证据，不把观察方法当成事实结论。你说的是哪个行业或主题？简称也可以。')
    if re.search(r'风险|亏|赔|套|焦虑|难受|睡不着', text):
        return ('这种担忧可以理解。先把已经确认的事实、价格波动和自己的资金期限分开，避免因急于回本作决定。'
                '我没有读取你的账户；可以先帮你梳理投资理由、集中度或风险来源。你希望先看哪一项？')
    if re.search(r'怎么|如何|分析|研究|投资|股票|证券', text):
        return ('可以先按“研究对象→时间范围→证据→风险”的顺序展开：看价格和成交，再核对公开消息，最后区分已知事实与判断。'
                '目前还缺少你希望研究的对象或主题，不能据此给出具体行情结论。直接说公司简称、行业，或你关心的现象即可。')
    if re.search(r'这个|那个|继续|展开|详细', text):
        return ('可以继续展开，但这句话还不能唯一确定要接着讨论的对象。'
                '你是想继续看上一家公司的近况、消息，还是解释刚才的概念？回复其中一项即可，不必提供账户资料。')
    return ('我可以帮助梳理证券研究问题，或解释金融概念。你不必使用固定问法，公司简称、口语描述和完整问题都可以。'
            '这句话还缺少可确认的对象或主题；请补充你想了解的人、事、公司或概念，我会先回答能确认的部分，再说明需要核实的内容。')
