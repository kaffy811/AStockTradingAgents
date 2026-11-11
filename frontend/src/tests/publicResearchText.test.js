import { describe, expect, it } from 'vitest'
import { originalReportLink, publicResearchText } from '../utils/publicResearchText.js'

describe('public research presentation', () => {
  it('keeps evidence values and dates while hiding provider labels in saved answers', () => {
    const oldAnswer = [
      '## 关键数据',
      '- 东方财富 42.10 元（截至 2026-11-09；来源：Tushare）',
      '## 来源',
      'CNINFO / Tushare',
      '## 数据限制',
      '仅有收盘价。',
    ].join('\n')
    const shown = publicResearchText(oldAnswer)
    expect(shown).toContain('东方财富 42.10 元（截至 2026-11-09）')
    expect(shown).toContain('仅有收盘价。')
    expect(shown).not.toMatch(/Tushare|CNINFO|## 来源/i)
  })

  it('preserves official PDFs through a neutral link and rejects lookalike hosts', () => {
    const url = 'https://static.cninfo.com.cn/report.pdf'
    const answer = `2026 年三季报官方 PDF：${url}`
    expect(originalReportLink(answer)).toBe(url)
    expect(publicResearchText(answer)).not.toContain('cninfo')
    expect(originalReportLink('官方 PDF：https://static.cninfo.com.cn.example.org/report.pdf')).toBeNull()
  })
})
