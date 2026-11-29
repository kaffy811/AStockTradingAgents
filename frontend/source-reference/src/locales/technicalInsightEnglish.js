// Rule-generated descriptions must work without an LLM or translation request.
// Captures preserve the source's formatted numbers and scale labels verbatim.
const number = '(-?[\\d,.]+)'
const rules = []
function add(source, target) {
  const parts = source.split('{}')
  const pattern = parts.map(part => part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join(number)
  rules.push([new RegExp(`^${pattern}$`, 'u'), target])
}

for (const [position, description] of [
  ['上方，短中期趋势偏强。', 'above both averages, suggesting a stronger recent price trend.'],
  ['下方，短中期趋势偏弱。', 'below both averages, suggesting a weaker recent price trend.'],
]) {
  add(`收盘价（{}）位于 MA5（{}）与 MA20（{}）${position}`,
    `The closing price ({}) is ${description} The 5-day average is {}; the 20-day average is {}.`)
}
add('收盘价（{}）处于 MA5（{}）与 MA20（{}）之间，趋势震荡，仍需观察。',
  'The closing price ({}) is between its 5-day average ({}) and 20-day average ({}). The recent price trend is mixed.')

for (const [change, description] of [['放大', 'higher'], ['萎缩', 'lower']]) {
  for (const unit5 of ['', '万', '亿']) for (const unit20 of ['', '万', '亿']) {
    const scale = unit => unit === '万' ? ' ten thousand' : unit === '亿' ? ' hundred million' : ''
    add(`近 5 日均量（{}${unit5}）较近 20 日均量（{}${unit20}）${change}，比值约 {}，量能偏${change === '放大' ? '强' : '弱'}。`,
      `Average trading volume over 5 days ({}${scale(unit5)}) is ${description} than over 20 days ({}${scale(unit20)}). Their ratio is about {}. This describes trading activity, not the future price direction.`)
  }
}
add('近 5 日均量与近 20 日均量基本持平（比值 {}），量能震荡，仍需观察。',
  'Average trading volume over 5 days is close to its 20-day average (ratio {}). Trading activity is broadly unchanged.')

for (const [ending, description] of [
  ['上方，柱状线为正且扩张，动能偏强。', 'positive and growing, suggesting stronger recent momentum.'],
  ['上方，柱状线为正但收窄，动能震荡，仍需观察。', 'positive but shrinking, suggesting that recent momentum is easing.'],
  ['下方，柱状线为负且收窄，动能偏弱。', 'negative but shrinking in size. Recent momentum is still weak, though the negative signal is easing.'],
  ['下方，柱状线为负且扩张，短期动能偏弱。', 'negative and growing in size, suggesting weaker recent momentum.'],
]) {
  add(`DIF（{}）位于 DEA（{}）${ending}`,
    `MACD compares two price-trend lines: DIF ({}) and DEA ({}). Its histogram is ${description}`)
}

add('RSI(14) 当前值 {}，处于超买区域（≥ 70），短期偏强，注意过热风险。',
  'RSI(14) is {}, in the high range (≥ 70). Recent buying has been strong; this may signal overheating, but does not predict a price fall.')
add('RSI(14) 当前值 {}，处于超卖区域（≤ 30），短期偏弱，注意超跌可能性。',
  'RSI(14) is {}, in the low range (≤ 30). Recent selling has been strong; this does not guarantee a rebound.')
add('RSI(14) 当前值 {}，位于中轴上方（50~70），动能中性偏强。',
  'RSI(14) is {}, above its midpoint (50–70), suggesting moderately stronger recent momentum.')
add('RSI(14) 当前值 {}，位于中轴下方（30~50），动能中性偏弱，仍需观察。',
  'RSI(14) is {}, below its midpoint (30–50), suggesting moderately weaker recent momentum.')

const fixed = new Map([
  ['K线数量不足，多项指标无法计算，当前技术面解读有限。', 'There is not enough price history to calculate several indicators.'],
  ['多项技术指标偏强，价格处于相对强势区间。具体信号以各维度解读为准。', 'Several indicators suggest a stronger recent price trend. See the explanations below for each signal.'],
  ['多项技术指标偏弱，价格处于相对弱势区间。具体信号以各维度解读为准。', 'Several indicators suggest a weaker recent price trend. See the explanations below for each signal.'],
  ['技术面整体偏强，但存在部分分歧，仍需结合更多信息综合判断。', 'Recent price signals lean stronger, but some indicators disagree. They do not predict future returns.'],
  ['技术面整体偏弱，但存在部分分歧，仍需结合更多信息综合判断。', 'Recent price signals lean weaker, but some indicators disagree. They do not predict future returns.'],
  ['技术面多维信号混合，整体震荡，仍需观察后续走势。', 'The indicators give mixed signals about the recent price trend.'],
  ['数据不足，暂无法生成趋势解读。', 'There is not enough price history to describe the trend.'],
  ['数据不足，暂无法计算成交量均值对比（至少需要 20 根K线）。', 'At least 20 price bars with trading volume are needed for this comparison.'],
  ['成交量数据异常，暂无法生成量能解读。', 'Trading volume could not be calculated reliably.'],
  ['K线数量不足，暂无法计算 MACD（至少需要 34 根K线）。', 'At least 34 price bars are needed to calculate MACD.'],
  ['数据不足，暂无法生成 MACD 解读。', 'There is not enough valid data to describe MACD.'],
  ['K线数量不足，暂无法计算 RSI（至少需要 15 根K线）。', 'At least 15 price bars are needed to calculate RSI.'],
  ['数据不足，暂无法生成 RSI 解读。', 'There is not enough valid data to describe RSI.'],
  ['以上解读基于规则型算法，仅描述价格与指标的当前状态，不构成任何投资建议。', 'These rule-based explanations describe historical prices and indicators. They are not predictions or investment advice.'],
])

export function technicalInsightEnglish(text) {
  if (fixed.has(text)) return fixed.get(text)
  for (const [pattern, target] of rules) {
    const match = text.match(pattern)
    if (!match) continue
    let index = 1
    return target.replaceAll('{}', () => match[index++])
  }
  return null
}
