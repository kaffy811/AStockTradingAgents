import { createApp, h, nextTick, reactive } from 'vue'
import { afterEach, expect, it } from 'vitest'
import Messages from '../components/chat/ChatMessageList.vue'
import { normalizeResearchMetadata } from '../utils/researchFulfillment.js'
const apps=[]
afterEach(()=>apps.splice(0).forEach(app=>app.unmount()))
it.each(['fulfilled','partial','unavailable','failed'])('hides status card for %s without removing content or changing metadata',async fulfillment=>{
 const metadata={response_kind:'industry_market',fulfillment,reason_code:'INDUSTRY_MARKET_LATEST_ONLY',as_of:'2026-11-17T08:10:00Z',coverage:'industry_market_samples',task_outcomes:[{task_id:'industry_market',kind:'industry_market',state:fulfillment==='fulfilled'?'answered':fulfillment==='partial'?'partial':'unavailable'}]}
 const research=normalizeResearchMetadata(metadata)
 const original=JSON.stringify(research)
 const props=reactive({messages:[{id:'saved-answer',role:'assistant',content:'回答正文；实际行情日期仍在正文。',status:'done',research}],sessionId:'saved-session'})
 const host=document.createElement('div');const app=createApp({render:()=>h(Messages,props)});app.mount(host);apps.push(app);await nextTick()
 expect(host.querySelector('.research-status')).toBeNull()
 expect(host.querySelector('.msg-text-md').textContent).toContain('实际行情日期仍在正文')
 expect(host.textContent).not.toContain('数据覆盖范围')
 expect(host.textContent).not.toContain('数据限制')
 expect(JSON.stringify(props.messages[0].research)).toBe(original)
 props.messages[0].isStreaming=true;await nextTick()
 expect(host.querySelector('.research-status')).toBeNull()
 props.messages[0].isStreaming=false;await nextTick()
 expect(host.querySelector('.research-status')).toBeNull()
})
