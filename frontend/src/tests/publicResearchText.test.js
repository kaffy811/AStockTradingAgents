import { describe, expect, it } from 'vitest'
import { originalReportLink, publicResearchText, reportEvidenceLink } from '../utils/publicResearchText.js'

describe('public research presentation', () => {
  it('removes hidden provider links without leaving broken Markdown', () => {
    const shown = publicResearchText('- 公司公告 · [CNINFO原文](<https://static.cninfo.com.cn/notice.pdf>)')
    expect(shown).toContain('公司公告')
    expect(shown).not.toMatch(/cninfo|\]\(|https:/i)
  })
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

  it('pins evidence to its PDF digest even when the official URL is unchanged', () => {
    const row = { report_id: 42428, page_start: 2, pdf_url: 'https://static.cninfo.com.cn/report.pdf' }
    const older = 'a'.repeat(64)
    const newer = 'b'.repeat(64)
    for (const digest of [older, newer]) {
      expect(reportEvidenceLink({ ...row, pdf_sha256: digest }, '002428.SZ'))
        .toBe(`/api/v1/stocks/CN/002428.SZ/reports/42428/pdf/${digest}.pdf#page=2`)
    }
    expect(reportEvidenceLink(row, '002428')).toBeNull()
    expect(reportEvidenceLink({ ...row, pdf_sha256: '../file' }, '002428')).toBeNull()
    expect(reportEvidenceLink({ ...row, pdf_sha256: newer }, '../002428')).toBeNull()
  })
})
