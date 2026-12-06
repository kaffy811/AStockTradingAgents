import { createApp, h, nextTick } from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
vi.mock('../api/chat.js',()=>({getChatMessageEvidence:vi.fn()}))
import { getChatMessageEvidence } from '../api/chat.js'
import Evidence from '../components/chat/ChatEvidencePanel.vue'
import Status from '../components/chat/ChatResearchStatusCard.vue'
import { normalizeResearchMetadata } from '../utils/researchFulfillment.js'
const apps=[]
afterEach(()=>{apps.splice(0).forEach(app=>app.unmount());vi.clearAllMocks()})
function mount(component,props){const host=document.createElement('div');const app=createApp({render:()=>h(component,props)});app.mount(host);apps.push(app);return host}
it('industry-market results have a market scope, not a missing-news error',()=>{
 const research=normalizeResearchMetadata({response_kind:'industry_market',fulfillment:'partial',reason_code:'INDUSTRY_MARKET_LATEST_ONLY',coverage:'industry_market_samples',as_of:'2026-11-16T10:00:00Z'})
 const host=mount(Status,{research})
 expect(host.textContent).toContain('已整理行业行情线索')
 expect(host.textContent).toContain('同一日线批次')
 expect(host.textContent).toContain('北京时间')
 expect(host.textContent).not.toMatch(/已批准|未提供|行业新闻来源/)
 expect(research.completed).toBe(false)
})
it('missing data labels the query time, rather than claiming a data timestamp',()=>{
 const host=mount(Status,{research:normalizeResearchMetadata({response_kind:'industry_market',fulfillment:'unavailable',reason_code:'INDUSTRY_MARKET_SNAPSHOT_MISSING',coverage:'industry_market_samples',as_of:'2026-11-16T10:00:00Z'})})
 expect(host.textContent).toContain('查询时点')
 expect(host.textContent).not.toContain('数据截至时间')
})
it('v5 evidence displays sector sample metrics with the right units and dates',async()=>{
 getChatMessageEvidence.mockResolvedValue({message_id:'m',payload:{version:5,kind:'industry_market',source_count:1,scope:{is_official_industry_index:false},records:[{
 evidence_id:'a'.repeat(64),name:'银行',avg_change_pct:1.25,amount_cny:200000000,up_count:8,sample_count:10,coverage_pct:100,trade_date:'2026-11-16'}]}})
 const host=mount(Evidence,{sessionId:'s',messageId:'m'});host.querySelector('button').click();await nextTick()
 await vi.waitFor(()=>expect(host.querySelector('table')).not.toBeNull())
 expect(host.textContent).toContain('非官方行业指数')
 expect(host.textContent).toContain('样本平均涨跌幅')
 expect(host.textContent).toContain('1.25%')
 expect(host.textContent).toContain('2.00')
 expect(host.textContent).not.toMatch(/已核验官方公告|行业热门股排行/)
})
