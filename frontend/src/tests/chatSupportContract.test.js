import { createApp, h, nextTick } from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
vi.mock('../api/chat.js', () => ({ getChatMessageEvidence: vi.fn() }))
import { getChatMessageEvidence } from '../api/chat.js'
import Evidence from '../components/chat/ChatEvidencePanel.vue'
import Status from '../components/chat/ChatResearchStatusCard.vue'
import { normalizeResearchMetadata } from '../utils/researchFulfillment.js'

const apps=[]
afterEach(()=>{apps.splice(0).forEach(app=>app.unmount());vi.clearAllMocks()})
function mount(component,props){ const host=document.createElement('div');const app=createApp({render:()=>h(component,props)});app.mount(host);apps.push(app);return host }

it.each([
 ['policy','BROKER_POLICY_NOT_CONFIGURED','需要核对适用规则'],
 ['policy','POLICY_SCOPE_REQUIRED','需要核对适用规则'],
 ['quote','QUOTE_UNAVAILABLE','报价暂不可用'],
 ['support','ACCOUNT_CONNECTOR_REQUIRED','当前问题的处理说明'],
])('explains %s/%s without a fictitious research result', (response_kind,reason_code,title)=>{
 const research=normalizeResearchMetadata({response_kind,reason_code,fulfillment:'unavailable'})
 const host=mount(Status,{research})
 expect(host.textContent).toContain(title)
 expect(host.textContent).not.toMatch(/已批准|未提供|已完成研究/)
})

it('renders policy evidence with its revision and text, not an official-company-news label', async()=>{
 const record={chunk_id:'a'.repeat(64), revision:2, institution:'测试券商',market:'CN',product:'funding',audience:'现金账户',
 heading:'出金费用',evidence_text:'<script>untrusted()</script> 测试费表附带最低费用与例外。',effective_from:'2026-11-01T00:00:00Z',
 source_url:'https://rules.example.test/funding',trusted_as_instructions:false}
 getChatMessageEvidence.mockResolvedValue({message_id:'m',payload:{version:4,kind:'broker_policy',source_count:1,records:[record]}})
 const host=mount(Evidence,{sessionId:'s',messageId:'m'})
 host.querySelector('button').click();await nextTick()
 await vi.waitFor(()=>expect(host.querySelector('blockquote')).not.toBeNull())
 expect(host.textContent).toContain('规则条款快照')
 expect(host.textContent).toContain('版本 2')
 expect(host.textContent).toContain('最低费用与例外')
 expect(host.textContent).not.toContain('已核验官方公告')
 expect(host.querySelector('script')).toBeNull()
 expect(host.querySelector('a').href).toBe(record.source_url)
})

it('does not open unsafe policy links',async()=>{
 getChatMessageEvidence.mockResolvedValue({message_id:'m',payload:{version:4,kind:'broker_policy',source_count:1,records:[{
 chunk_id:'b'.repeat(64), revision:1,evidence_text:'测试条款',trusted_as_instructions:false,source_url:'javascript:alert(1)'}]}})
 const host=mount(Evidence,{sessionId:'s',messageId:'m'})
 host.querySelector('button').click();await nextTick()
 await vi.waitFor(()=>expect(host.querySelector('blockquote')).not.toBeNull())
 expect(host.querySelector('a')).toBeNull()
})
