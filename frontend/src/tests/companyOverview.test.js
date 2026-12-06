import { createApp, h } from 'vue'
import { afterEach, expect, it } from 'vitest'
import Panel from '../components/chat/ChatThinkingMiniPanel.vue'
import Status from '../components/chat/ChatResearchStatusCard.vue'
import { normalizeResearchMetadata } from '../utils/researchFulfillment.js'
const apps=[]
afterEach(()=>apps.splice(0).forEach(app=>app.unmount()))
function mount(component,props){const host=document.createElement('div');const app=createApp({render:()=>h(component,props)});app.mount(host);apps.push(app);return host}
it('legacy replies without fulfillment cannot claim completed analysis',()=>{
 const host=mount(Panel,{status:'done',thinkingEvents:[{phase:'problem_analysis',content:'已识别问题',status:'completed'}]})
 expect(host.textContent).not.toContain('已完成分析')
 expect(host.querySelector('.think-done-check')).toBeNull()
 expect(host.textContent).toContain('完成情况未确认')
})
it('overview is visibly partial and never a complete-analysis check',()=>{
 const research=normalizeResearchMetadata({response_kind:'company_overview',fulfillment:'partial',reason_code:'COMPANY_OVERVIEW_LIMITED',as_of:'2026-11-16T16:00:00Z',coverage:'company_market_and_news'})
 const host=mount(Status,{research})
 expect(host.textContent).toContain('已整理部分行情与消息')
 expect(host.textContent).toContain('不含财报自动分析')
 expect(research.completed).toBe(false)
})
it('empty overview is explicitly unavailable',()=>{
 const research=normalizeResearchMetadata({response_kind:'company_overview',fulfillment:'unavailable',reason_code:'COMPANY_OVERVIEW_UNAVAILABLE'})
 expect(research.title).toBe('当前资料不足以整理近况')
 expect(research.completed).toBe(false)
})
