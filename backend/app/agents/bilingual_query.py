"""Canonical vocabulary for the supported research intents, without an LLM.

Only the internal routing copy is normalized. User messages, ticker codes,
numbers and the requested response language remain unchanged.
"""
from __future__ import annotations
import re

_ALIASES = [
    (r"\b(?:what is|what are|what does|how to understand)\b", "什么是"),
    (r"\b(?:official report|report)\s+(?:pdf|link|url)\b|\bofficial\s+pdf\b", "官方PDF"),
    (r"\b(?:capital|fund) flows?\b", "资金流"),
    (r"\b(?:kweichow\s+)?moutai\b", "茅台"),
    (r"\bcatl\b|\bcontemporary amperex(?: technology)?\b", "宁德时代"),
    (r"\btencent(?: holdings)?\b", "腾讯"),
    (r"\bchina merchants bank\b", "招商银行"),
    (r"\bping an bank\b", "平安银行"),
    (r"\bping an(?: insurance)?\b", "中国平安"),
    (r"\bboe(?: technology)?\b", "京东方"),
    (r"\bwuliangye\b", "五粮液"), (r"\bbyd\b", "比亚迪"),
    (r"\bzijin(?: mining)?\b", "紫金矿业"),
    (r"\b(?:cssc|china shipbuilding) special gases\b", "中船特气"),
    (r"\b(?:add|put)\s+(.{1,60}?)\s+(?:to|on)\s+(?:my\s+|the\s+)?watch\s*list\b", r"加入自选 \1"),
    (r"\b(?:add to|add)\s+(?:my\s+|the\s+)?watch\s*list\b", "加入自选"),
    (r"\b(?:generate|create|start|run|write)\s+(?:a\s+|an\s+|new\s+|full\s+|comprehensive\s+|analysis\s+|research\s+)*report\b", "生成报告"),
    (r"\bsave\s+(?:the\s+|this\s+|a\s+)?report\b", "保存报告"),
    (r"\b(?:explain|read|summarize)\s+(?:my\s+|the\s+|this\s+|latest\s+|last\s+|recent\s+)*report\b", "解读最近报告"),
    (r"\b(?:latest|last|recent|previous|historical|my)\s+(?:research\s+|analysis\s+)?reports?\b", "最近报告"),
    (r"\b(?:this|that) report\b", "这份报告"),
    (r"\bannual reports?\b", "年报"), (r"\bquarterly reports?\b", "季报"),
    (r"\bfinancial (?:statements?|reports?)\b", "财报"),
    (r"\b(?:compare|comparison|versus|vs\.?)\b", "对比"),
    (r"\b(?:sectors?|industries|industry)\b", "行业"),
    (r"\b(?:hot|popular|trending|active)\b", "热门"),
    (r"\b(?:watch\s*list)\b", "自选股"), (r"\b(?:portfolio|holdings)\b", "组合"),
    (r"\b(?:show|view|list)\s+(?:my\s+)?自选股\b", "查看自选股"),
    (r"\b(?:risks?|risk factors?)\b", "风险"),
    (r"\b(?:unusual|volatile|volatility|anomal(?:y|ies))\b", "异常波动"),
    (r"\b(?:scan|screen)\b", "巡检"),
    (r"\b(?:share|stock) price\b|\b(?:quotes?|price)\b", "股价"),
    (r"\b(?:news|announcements?|headlines?)\b", "新闻"),
    (r"\b(?:fundamental(?:s| analysis)?|valuation)\b", "基本面"),
    (r"\b(?:technical(?: analysis)?|candlesticks?|moving averages?)\b", "技术面"),
    (r"\b(?:charts?|k[- ]?line)\b", "K线"),
    (r"\b(?:peers?|competitors?)\b", "同行"),
    (r"\b(?:revenue|sales)\b", "营业收入"), (r"\bnet profit\b", "净利润"),
    (r"\b(?:business segments?|business|products?)\b", "业务"),
    (r"\b(?:governance|directors?)\b", "治理"),
    (r"\b(?:predict(?:ion)?|guarantee[ds]?|future)\b", "预测"),
    (r"\b(?:operating )?cash flow\b", "经营现金流"),
    (r"\b(?:latest|recent|current|today)\b", "最新"),
    (r"\b(?:stocks?|companies)\b", "股票"),
    (r"\b(?:why|what caused)\b", "为什么"),
    (r"\b(?:rise|rising|rose|surge|rally|up)\b", "涨"),
    (r"\b(?:fall|falling|fell|drop|decline|down)\b", "跌"),
    (r"\b(?:analy[sz]e|research)\b", "分析"),
    (r"\b(?:then|afterwards|also)\b", "然后"), (r"\band\b", "和"),
    (r"\b(?:buy|sell|target price|stop loss|position sizing|should i hold)\b", "买入"),
]
_RULES = [(re.compile(pattern, re.I), replacement) for pattern, replacement in _ALIASES]


def routing_query(query: str) -> str:
    text = query or ""
    # A negated action is not converted to an affirmative action trigger.
    text = re.sub(r"\b(?:do not|don't|never)\s+(?:add|save|generate|create|start|buy|sell)\b", "不要执行", text, flags=re.I)
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    return text
