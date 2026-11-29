"""Useful, non-factual guidance when company evidence is unavailable."""
import re


def research_guidance(question: str) -> str:
    # Match dimensions independently so a compound question still gets a useful
    # method for each requested part. Never infer company values or conclusions.
    dimensions = [
        (r'估值|市盈率|市净率|\bP/?E\b|\bP/?B\b', '估值：先统一股价日期和盈利口径，再比较同行与历史区间；低倍数本身不能证明低估。'),
        (r'现金流|利润|营收|财报|年报|基本面', '经营与财报：区分单季和累计数据，核对收入、利润与经营现金流是否一致，再查看附注中的一次性项目。'),
        (r'为什么|涨|跌|异动|行情|股价', '行情：先核对行情时间、交易日和复权口径，再与同期指数比较；新闻与价格同时变化不能单独证明因果关系。'),
        (r'新闻|消息|公告|催化', '消息：按公司、发布时间和原文核对，区分官方公告、媒体报道和行业提及，再判断哪些内容仍需验证。'),
        (r'对比|比较|相比', '公司对比：使用相同期间、币种和会计口径，分别列出两家公司的已知值与缺失项，避免把缺失值当成零。'),
        (r'风险|负债|偿债', '风险：结合债务到期结构、现金余额、经营现金流和或有负债判断，不能只用一个比率得出结论。'),
    ]
    steps = [text for pattern, text in dimensions if re.search(pattern, question, re.I)]
    if not steps:
        steps = ['可以从业务收入、盈利质量、现金流、偿债能力和估值五个方面逐项研究，并记录每项数据的期间与来源。']
    return ('本次暂未取得可核对的公司数据，无法给出该公司的事实结论。数据服务异常不代表公司没有相关信息。\n\n'
            '**可以先采用以下分析方法：**\n\n' + '\n'.join('- ' + step for step in steps)
            + '\n\n以上是分析方法，尚未用于该公司的实证分析。可稍后重试，或指定报告期间、新闻原文或要比较的指标。')
