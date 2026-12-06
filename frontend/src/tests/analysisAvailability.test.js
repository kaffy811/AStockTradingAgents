import { createApp, nextTick } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { readAnalysisAvailability } from '../utils/analysisAvailability.js'
import { baseFetch } from '../api/http.js'
import StockInputPanel from '../components/StockInputPanel.vue'
import View from '../views/ComprehensiveAnalysisView.vue'
import { createAnalysisRun, runComprehensiveAnalysisV2, getAnalysisRun, subscribeAnalysisEvents } from '../api/analysis.js'
vi.mock('../api/analysis.js',()=>({createAnalysisRun:vi.fn(),runComprehensiveAnalysisV2:vi.fn(),getAnalysisRun:vi.fn(),subscribeAnalysisEvents:vi.fn(),cancelAnalysisRun:vi.fn()}))
vi.mock('../components/AppHeader.vue',()=>({default:{render(){return null}}}))
vi.mock('../components/HomeDashboardPanel.vue',()=>({default:{render(){return null}}}))
vi.mock('../components/DiscoveryPanel.vue',()=>({default:{render(){return null}}}))
vi.mock('../components/RecentSearchList.vue',()=>({default:{render(){return null}}}))
vi.mock('../components/StockIdentityCard.vue',()=>({default:{render(){return null}}}))
vi.mock('../components/StockSearchBox.vue',()=>({default:{render(){return null}}}))
vi.mock('../api/reports.js',()=>({listReports:vi.fn(async()=>[]),createReport:vi.fn()}))
vi.mock('../api/watchlist.js',()=>({getWatchlistEnriched:vi.fn(async()=>[])}))
vi.mock('../api/industries.js',()=>({listIndustries:vi.fn(async()=>[]),getIndustryHotStocks:vi.fn(async()=>[])}))
let apps=[]
beforeEach(()=>{localStorage.clear();setActivePinia(createPinia());vi.stubGlobal('fetch',vi.fn());vi.clearAllMocks()})
afterEach(()=>{apps.forEach(a=>a.unmount());apps=[];vi.unstubAllGlobals()})
const flush=async()=>{for(let i=0;i<8;i++)await nextTick()}
function mount(comp,props={}){const el=document.createElement('div');const app=createApp(comp,props);app.use(createPinia());app.mount(el);apps.push(app);return el}

it.each([false,true])('accepts only the explicit server boolean %s',async enabled=>{
 fetch.mockResolvedValue(new Response(JSON.stringify({analysis_generation:{enabled}})))
 expect(await readAnalysisAvailability()).toBe(enabled)
 expect(fetch.mock.calls[0][1].cache).toBe('no-store')
})
it.each([{}, {analysis_generation:{enabled:'true'}}, {analysis_generation:{enabled:1}}])('fails closed on missing or malformed availability',async body=>{
 fetch.mockResolvedValue(new Response(JSON.stringify(body)))
 expect(await readAnalysisAvailability()).toBeNull()
})
it('keeps unknown distinct from a verified pause on network failure',async()=>{
 fetch.mockRejectedValue(new TypeError('offline'))
 expect(await readAnalysisAvailability()).toBeNull()
})
it.each([
 {error_code:'ANALYSIS_GENERATION_DISABLED',detail:'AI 个股分析当前暂停',retryable:false},
 {detail:{error_code:'ANALYSIS_GENERATION_DISABLED',message:'AI 个股分析当前暂停',retryable:false}},
])('preserves the terminal refusal and human explanation in HTTP 503',async body=>{
 fetch.mockResolvedValue(new Response(JSON.stringify(body),{status:503}))
 await expect(baseFetch('/analysis/runs',{method:'POST'})).rejects.toMatchObject({status:503,errorCode:'ANALYSIS_GENERATION_DISABLED',message:'AI 个股分析当前暂停',retryable:false})
})
it('disables the generator and blocks Enter submission while leaving stock selection intact',async()=>{
 const onAnalyze=vi.fn();const el=mount(StockInputPanel,{initialSymbol:'000333',analysisDisabled:true,onAnalyze})
 expect(el.querySelector('button').disabled).toBe(true)
 el.querySelector('button').click();await flush();expect(onAnalyze).not.toHaveBeenCalled()
 expect(el.textContent).toContain('分析暂不可用')
})
async function mountView(enabled){
 fetch.mockResolvedValue(new Response(JSON.stringify({analysis_generation:{enabled}})))
 const router=createRouter({history:createMemoryHistory(),routes:[{path:'/',component:{render(){return null}}},{path:'/stocks/:market/:symbol',name:'StockDetail',component:{render(){return null}}}]})
 await router.push('/?market=CN&symbol=000333');await router.isReady()
 const el=document.createElement('div');const app=createApp(View);app.use(createPinia());app.use(router);app.mount(el);apps.push(app);await flush();return el
}
it('shows the paused state with useful navigation and no create request',async()=>{
 const el=await mountView(false)
 expect(el.querySelector('[data-testid=analysis-paused]').textContent).toContain('当前暂停')
 expect(el.querySelector('a[href="/stocks/CN/000333"]')).not.toBeNull()
 expect(createAnalysisRun).not.toHaveBeenCalled();expect(runComprehensiveAnalysisV2).not.toHaveBeenCalled()
 expect(el.textContent).not.toContain('即将分析')
})
it('does not automatically resend a terminal server refusal to the legacy generator',async()=>{
 createAnalysisRun.mockRejectedValue(Object.assign(new Error('AI 个股分析当前暂停'),{status:503,retryable:false}))
 const el=await mountView(true)
 const submit=el.querySelector('.submit-group button')
 expect(submit).toBeTruthy();expect(submit.disabled).toBe(false);submit.click();await flush()
 expect(createAnalysisRun).toHaveBeenCalledTimes(1)
 expect(runComprehensiveAnalysisV2).not.toHaveBeenCalled()
 expect(el.querySelector('[data-testid=analysis-paused]')).not.toBeNull()
 expect(el.textContent).not.toContain('上游行情、财务数据')
})


it.each(['create-lost','progress-drop','progress-only'])('never starts a second paid generator after %s',async mode=>{
 if(mode==='create-lost')createAnalysisRun.mockRejectedValue(new TypeError('connection lost'))
 else {
  createAnalysisRun.mockResolvedValue({run_id:'existing-run'})
  subscribeAnalysisEvents.mockImplementation(async(id,callbacks)=>{
   callbacks.onEvent({event:'analysis_started'})
   if(mode==='progress-drop')callbacks.onError(new Error('connection lost'))
  })
  getAnalysisRun.mockResolvedValue({status:'running'})
 }
 const el=await mountView(true)
 el.querySelector('.submit-group button').click();await flush()
 expect(createAnalysisRun).toHaveBeenCalledTimes(1)
 expect(runComprehensiveAnalysisV2).not.toHaveBeenCalled()
 if(mode!=='create-lost')expect(getAnalysisRun).toHaveBeenCalledWith('existing-run')
 expect(el.textContent).not.toContain('分析完成但未收到报告')
})
