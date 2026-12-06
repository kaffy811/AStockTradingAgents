import { createApp, h, nextTick } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import ReportChat from '../components/fundamentals/ReportChatPanel.vue'
import ReportQa from '../components/company-v2/reports/CompanyV2ReportQaPanel.vue'
import Timeline from '../components/company-v2/CompanyV2ReportTimeline.vue'
import { REPORT_QA_UI_ENABLED, FULL_REPORT_UI_ENABLED, readResearchCapabilities } from '../utils/researchCapabilities.js'
import { normalizeResearchMetadata } from '../utils/researchFulfillment.js'
const apps=[]
beforeEach(()=>{setActivePinia(createPinia());localStorage.clear();vi.stubGlobal('fetch',vi.fn())})
afterEach(()=>{apps.splice(0).forEach(app=>app.unmount());vi.unstubAllGlobals()})
function mount(comp,props){const host=document.createElement('div');const app=createApp({render:()=>h(comp,props)});app.use(createPinia());app.mount(host);apps.push(app);return host}
it('defaults both research modules off even if server offers true',async()=>{
 expect(REPORT_QA_UI_ENABLED).toBe(false);expect(FULL_REPORT_UI_ENABLED).toBe(false)
 fetch.mockResolvedValue({ok:true,json:async()=>({report_qa_enabled:true,full_report_analysis_enabled:true})})
 expect(await readResearchCapabilities()).toEqual({report_qa_enabled:false,full_report_analysis_enabled:false})
 expect(fetch.mock.calls[0][1].cache).toBe('no-store')
})
it('hides standalone report chat without readiness or model requests',async()=>{
 const host=mount(ReportChat,{market:'CN',stockCode:'000333'});await nextTick()
 expect(host.querySelector('textarea')).toBeNull();expect(host.querySelector('.rcp-root')).toBeNull()
 expect(fetch).not.toHaveBeenCalled()
})
it('hides the secondary keyword panel and does not query or build indexes',async()=>{
 const host=mount(ReportQa,{market:'CN',symbol:'000333',report:{id:1},reports:[]});await nextTick()
 expect(host.querySelector('form')).toBeNull();expect(host.querySelector('[data-testid=report-qa-panel]')).toBeNull()
 expect(fetch).not.toHaveBeenCalled()
})
it('keeps official PDF links and removes QA/debug/analysis actions from the timeline',async()=>{
 const host=mount(Timeline,{market:'CN',symbol:'000333',debugMode:true,reports:[{id:1,report_year:2025,report_type:'annual',pdf_url:'https://static.cninfo.com.cn/finalpage/test.pdf',title:'官方年报',download_status:'downloaded',parsed:true,rag_status:'indexed'}]});await nextTick()
 expect(host.querySelector('a[href="https://static.cninfo.com.cn/finalpage/test.pdf"]')).not.toBeNull()
 expect(host.querySelector('[data-testid=report-qa-toggle-btn]')).toBeNull()
 expect(host.textContent).not.toMatch(/定位报告原文|全文深度分析|AI 校对/)
})
it('shows a permanent maintenance answer without suggesting a retry',()=>{
 const view=normalizeResearchMetadata({fulfillment:'unavailable',reason_code:'REPORT_QA_DISABLED'})
 expect(view.title).toBe('问财报已下线');expect(view.retryable).toBe(false)
})
it('routes all direct full-report URLs to the maintenance view',async()=>{
 const {default:router}=await import('../router/index.js');const {default:disabled}=await import('../views/ResearchUnavailableView.vue')
 for(const name of ['FullReportBeta','MyFullReports','FullReportAnalysis']){
  const route=router.getRoutes().find(r=>r.name===name)
  expect((await route.components.default()).default).toBe(disabled)
 }
})

it('ends the thinking panel with maintenance rather than a completed analysis',async()=>{
 const {default:Mini}=await import('../components/chat/ChatThinkingMiniPanel.vue')
 const host=mount(Mini,{isStreaming:false,status:'done',fulfillment:'unavailable',reasonCode:'REPORT_QA_DISABLED'})
 await nextTick();expect(host.textContent).toContain('问财报已下线');expect(host.textContent).not.toMatch(/已完成分析|当前缺少|数据不足/)
})
