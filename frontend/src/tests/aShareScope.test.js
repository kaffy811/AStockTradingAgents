import { afterEach, expect, it } from 'vitest'
import { getSettings, saveSettings } from '../utils/settings.js'
import { getCompareList, addCompareStock } from '../utils/compareStorage.js'
import { normalizeResearchMetadata } from '../utils/researchFulfillment.js'

afterEach(() => localStorage.clear())
it('keeps the market on A shares even when an old preference or update supplies another market', () => {
  saveSettings({ default_market: 'HK' })
  expect(getSettings().default_market).toBe('CN')
  saveSettings({ default_market: 'US', language: 'en-US' })
  expect(getSettings().default_market).toBe('CN')
  expect(getSettings().language).toBe('en-US')
})
it('excludes unsupported securities from saved comparisons', () => {
  localStorage.setItem('tradingagents:compare_list:v1', JSON.stringify([
    { market: 'HK', symbol: '00700' }, { market: 'CN', symbol: '600036' },
  ]))
  expect(getCompareList()).toEqual([{ market: 'CN', symbol: '600036' }])
  expect(addCompareStock({ market: 'US', symbol: 'AAPL' }).ok).toBe(false)
})
it('labels education as knowledge and missing data as unavailable', () => {
  expect(normalizeResearchMetadata({ response_kind: 'education', fulfillment: 'fulfilled' }).title).toBe('金融知识解答')
  expect(normalizeResearchMetadata({ fulfillment: 'unavailable' }).completed).toBe(false)
})
it('names the keyword locator accurately and hides internal embedding identifiers', async () => {
  const panel = await import('../components/company-v2/reports/CompanyV2ReportQaPanel.vue?raw')
  expect(panel.default).toContain('财报关键词定位')
  expect(panel.default).not.toContain("return ragStatus.value.embedding_model")
})
