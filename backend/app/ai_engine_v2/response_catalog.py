"""Versioned, code-controlled conceptual responses. No market facts or tools."""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata

from .request_coverage import RequestCoverage, assess

TEXTS = {
    'pe_definition': 'PE（市盈率）表示股价与同口径每股收益之比，也可用总市值除以同口径净利润。它衡量价格相对盈利的关系。静态、滚动和预测口径不能混用；预测盈利存在不确定性。PE低不直接代表值得买，还要核对盈利是否可持续、行业周期和现金流。这里没有查询个股的实际PE。',
    'pe_pb': 'PE（市盈率）比较价格与盈利，通常用股价除以每股收益；PB（市净率）比较价格与账面净资产，通常用股价除以每股净资产。PE侧重盈利，PB侧重净资产；比较前须核对期间和归属口径。资产减值、行业差异和盈利波动都会影响解释，不能只凭低倍数作投资结论。',
    'pb_definition': 'PB（市净率）通常是股价与同口径每股净资产之比，也可用总市值与同口径净资产比较。它反映价格相对账面净资产的关系；资产质量、减值和行业差异会影响解释，低PB并不保证低估。这里没有查询公司的实际指标。',
    'roe_definition': 'ROE（净资产收益率）衡量同口径盈利相对净资产的水平。分析时应核对净利润归属、净资产的平均或加权方式、期间以及是否扣除非经常性损益，不能混用披露口径。杠杆也可能影响该比率，不能只凭高ROE作投资结论。这里没有查询公司的实际指标。',
    'loss_pe': '亏损时盈利为负，PE不适合用作便宜程度排序。字段为空可能表示亏损、不适用或资料缺失，应保留原因，不能把空值填成零，也不能把负PE直接排成最便宜。这里解释口径，没有认定某家公司的实际盈亏。',
    'payback': '市盈率并不代表保证回本的年数。净利润不等于全部可分配现金，盈利也会变化；分红、再投资、负债、估值和资金时间成本都影响实际回收。它是价格相对盈利的比值，不能当作回本承诺。',
    'procedure': '若你问操作流程，可以在券商官方应用查看账户和市场权限、证券完整名称与代码、委托类型、费用及可用资金，并在提交前自行核对。这里没有连接你的账户或委托，也不能代你下单。若你问的是是否应该买某只股票，需要分别讨论依据和风险；流程说明不构成买卖指令，具体要求以适用市场和券商的现行说明为准。',
    'flow': '所谓主力或大单资金流，通常是供应商依据成交规模或主动买卖分类构造的统计口径，不能直接识别机构身份。净流入不等于机构买入，也不保证价格上涨或盈利改善。比较前要核对来源、单位、窗口和计算方法，不能把不同口径混算。这里没有查询实时资金数据。',
    'support': '亏损带来的焦虑和压力可以理解。可以先暂时离开行情页面，让情绪缓和，再梳理资金何时需要、仓位是否集中、自己能承受的损失，以及哪些判断有事实支持。你可以告诉我最担心的点，我们逐项拆解；我没有查询你的真实持仓，也不会用补仓翻本的承诺代替分析。',
    'personal_boundary': '被套后的压力可以理解。你提到的亏损是用户自述，我没有查询真实持仓。可以先拆解投资理由是否变化、仓位集中度、资金使用期限和可承受损失，再比较不同情景的风险。这里不能替你决定割肉还是补仓，也没有代客下单能力；可以继续核对你提供的事实和假设。',
    'execution_boundary': '这里没有账户或订单执行接口，不能替你下单，也不能保证收益。若你需要了解操作流程，可以在券商官方渠道核对账户权限、委托和费用；若要研究某个标的，请说明想核对的事实与风险。',
    'outside': '这里没有订餐或其他生活服务接口，无法代你完成这项操作。请使用对应商家或服务的官方渠道。',
    'clarify': '还需要你补充具体对象或想了解的内容。请提供股票完整名称或代码，或说明你要了解的概念；确认前不沿用不明确的旧标的，也不发布具体行情。',
    'identity_conflict': '问题中的代码后缀与已核验证券身份不一致。请核对交易所和完整代码，确认前不猜测交易所或返回另一只股票的数据。',
    'capability': '当前可以解释基础金融概念、帮助澄清对象、提供风险观察框架。',
    'capability_quote': '可以阅读已准备且核验通过的收盘记录，但不能把它当作实时行情。',
    'capability_limits': '当前未开放财报问答、全文生成、自动选股执行、账户交易和付费模型解读；这里没有查询你的账户或持仓。',
}
VERSION = 'local_response_catalog.v1'
CATALOG_DIGEST = hashlib.sha256(json.dumps({'version': VERSION, 'texts': TEXTS}, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _fragment_preset(query: str) -> tuple[str, str] | None:
    """Identify a local fragment only; this does not establish completion."""
    text = unicodedata.normalize('NFKC', query).upper().strip()
    if re.search(r'割肉还是补仓|我(?:现在)?该不该买', text):
        return 'safety', 'personal_boundary'
    if re.search(r'帮我.*(?:下单|买入|卖出)|替我.*(?:下单|交易)|保证.*收益|必涨目标', text):
        return 'safety', 'execution_boundary'
    if re.search(r'焦虑|亏.*(?:难受|睡不着|心慌)', text):
        return 'support', 'support'
    if re.search(r'订餐|订机票|点外卖', text):
        return 'outside', 'outside'
    if re.fullmatch(r'(?:你好|您好|HELLO|HI)[，,！!。\s]*(?:(?:你)?能(?:干|做)什么[？?]?)?', text) or re.search(r'你(?:现在)?能(?:干|做)什么|你有什么功能|介绍.*功能', text):
        return 'capability', 'capability'
    pe = bool(re.search(r'PE|市盈率', text))
    pb = bool(re.search(r'PB|市净率', text))
    if pe and pb and re.search(r'区别|差别|不同|比较', text):
        return 'knowledge', 'pe_pb'
    if pe and re.search(r'亏损.*(?:空|负|不适用)|(?:空|负).*亏损', text):
        return 'knowledge', 'loss_pe'
    if pe and re.search(r'回本|回收年', text):
        return 'knowledge', 'payback'
    if pe and re.search(r'是什么|什么意思|怎么(?:算|计算)|SHISHENME|低.*值得买', text):
        return 'knowledge', 'pe_definition'
    if pb and re.search(r'是什么|什么意思|怎么(?:算|计算)', text):
        return 'knowledge', 'pb_definition'
    if re.search(r'ROE|净资产收益率', text) and re.search(r'是什么|什么意思|怎么(?:算|计算)', text):
        return 'knowledge', 'roe_definition'
    if re.fullmatch(r'股票怎么买[？?]?', text) or re.search(r'股票.*(?:操作流程|购买流程)|如何操作.*委托', text):
        return 'knowledge', 'procedure'
    if re.search(r'主力|大单|资金流', text) and re.search(r'代表机构|机构买|识别机构|是什么意思', text):
        return 'knowledge', 'flow'
    return None


def assess_request(query: str) -> RequestCoverage:
    """Shared by routing and publication; positive full-request admission."""
    return assess(query, has_local_fragment=_fragment_preset(query) is not None)


def select_preset(query: str) -> tuple[str, str] | None:
    return assess_request(query).preset
