import { createApp, h, nextTick } from 'vue'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import Form from '../components/EmailCodeForm.vue'
import { emailLoginConfigApi,requestEmailCodeApi } from '../api/auth.js'
const { auth }=vi.hoisted(()=>({auth:{token:'fixture',loginEmail:vi.fn()}}))
vi.mock('../stores/auth.js',()=>({useAuthStore:()=>auth}))
vi.mock('../api/auth.js',()=>({emailLoginConfigApi:vi.fn(),emailBindingStatusApi:vi.fn(),requestEmailCodeApi:vi.fn(),verifyEmailCodeApi:vi.fn()}))
const apps=[]
const flush=async()=>{for(let i=0;i<8;i++)await nextTick()}
beforeEach(()=>{localStorage.clear();vi.clearAllMocks();emailLoginConfigApi.mockResolvedValue({enabled:true,admission_mode:'self_service'});requestEmailCodeApi.mockResolvedValue({challenge_id:'fixture'.padEnd(32,'x'),retry_after:60})})
afterEach(()=>apps.splice(0).forEach(app=>app.unmount()))
async function mount(){const host=document.createElement('div');const app=createApp({render:()=>h(Form)});app.mount(host);apps.push(app);await flush();return host}
it.each(['new.public@163.com','new.public@qq.com','new.public@gmail.com'])('allows a public email request for %s but does not sign in before verification',async address=>{
 const host=await mount();expect(host.querySelector('h2').textContent).toBe('邮箱验证码登录')
 const input=host.querySelector('input[type=email]');input.value=address;input.dispatchEvent(new Event('input',{bubbles:true}));await flush()
 host.querySelector('form').dispatchEvent(new Event('submit',{bubbles:true,cancelable:true}));await flush()
 expect(requestEmailCodeApi).toHaveBeenCalledTimes(1)
 expect(requestEmailCodeApi.mock.calls[0][0]).toBe(address)
 expect(host.textContent).toContain('验证码已提交发送')
 expect(host.textContent).not.toContain('如果邮箱已获准使用')
 expect(host.querySelector('input[autocomplete=one-time-code]')).not.toBeNull()
 expect(auth.loginEmail).not.toHaveBeenCalled()
})
it('keeps invitation wording when the server retains allowlist mode',async()=>{
 emailLoginConfigApi.mockResolvedValue({enabled:true,admission_mode:'allowlist'})
 const host=await mount();expect(host.querySelector('h2').textContent).toBe('其他邮箱验证码登录')
})
it('keeps the entry hidden if the capability request fails',async()=>{
 emailLoginConfigApi.mockRejectedValue(new Error('offline'));const host=await mount();expect(host.querySelector('form')).toBeNull()
})
