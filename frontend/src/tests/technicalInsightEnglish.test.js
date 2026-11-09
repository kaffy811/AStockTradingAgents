import { afterEach, expect, it, vi } from 'vitest'
import { buildTrendInsight, buildVolumeInsight, buildMacdInsight, buildRsiInsight, buildTechnicalInsightSummary } from '../utils/technicalInsights.js'
import { displayText } from '../utils/englishPresentation.js'
import { setLocale } from '../utils/i18n.js'

afterEach(() => { setLocale('zh-CN'); vi.unstubAllGlobals() })

it('renders every rule-generated numeric description in English without a network request', () => {
  const fetch = vi.fn(); vi.stubGlobal('fetch', fetch)
  setLocale('en-US')
  const descriptions = []
  const candles = close => ({ candles: [{ close }] })
  for (const close of [9.12, 11.23, 13.45]) {
    descriptions.push(buildTrendInsight(candles(close), { ma5: [{ value: 10.01 }], ma20: [{ value: 12.34 }] }).message)
  }
  // Exercise independent volume scale labels, expansion, contraction and flat.
  for (const base of [100, 10000, 100000000]) for (const factor of [0.01, 1, 50]) {
    descriptions.push(buildVolumeInsight({ volumes: Array.from({ length: 20 }, (_, i) => ({ value: base * (i >= 15 ? factor : 1) })) }).message)
  }
  for (const histogram of [-2, -0.5, 0.5, 2]) {
    descriptions.push(buildMacdInsight([{ histogram: 1 }, { histogram, dif: -0.123, dea: 0.456 }]).message)
  }
  for (const value of [20.1, 40.2, 60.3, 80.4]) descriptions.push(buildRsiInsight([{ value }]).message)
  for (const source of descriptions) {
    const result = displayText(source)
    expect(result).not.toMatch(/[\u3400-\u9fff]|Translating|unavailable|undefined/)
    // Preserve every original number, sign and decimal; English labels cannot invent values.
    expect(result.match(/-?\d+(?:\.\d+)?/g)?.sort()).toEqual(source.match(/-?\d+(?:\.\d+)?/g)?.sort())
  }
  expect(fetch).not.toHaveBeenCalled()
})

it('handles empty data and the disclaimer locally and keeps Chinese unchanged', () => {
  const summary = buildTechnicalInsightSummary({})
  setLocale('en-US')
  for (const value of [summary.summary, ...['trend', 'volume', 'macd', 'rsi'].map(key => summary[key].message),
    buildTrendInsight({ candles: [{ close: NaN }] }, { ma5: [{ value: 1 }], ma20: [{ value: 2 }] }).message,
    buildMacdInsight([{ histogram: 1 }, { histogram: NaN }]).message,
    buildRsiInsight([{ value: NaN }]).message,
    '以上解读基于规则型算法，仅描述价格与指标的当前状态，不构成任何投资建议。']) {
    expect(displayText(value)).not.toMatch(/[\u3400-\u9fff]|Translating|unavailable/)
  }
  setLocale('zh-CN')
  expect(displayText(summary.summary)).toBe(summary.summary)
})
