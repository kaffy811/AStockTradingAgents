// Independent review assertions preserved; expected-correct behavior now passes.
import {createApp,nextTick,h} from 'vue'
import {it,expect,afterEach} from 'vitest'
import Risk from '../components/v2/RiskBudgetCalculator.vue'
import Screener from '../components/v2/ScreenerWorkbench.vue'
const apps=[]
afterEach(()=>apps.splice(0).forEach(x=>x.unmount()))
async function flush(){for(let i=0;i<8;i++)await nextTick()}
function mount(component,props,slot){const el=document.createElement('div');const app=createApp({render:()=>h(component,props,slot)});app.mount(el);apps.push(app);return el}
async function input(el,value){el.value=value;el.dispatchEvent(new Event('input'));await flush()}
it('risk output must be invalidated when its input parameters change',async()=>{
 const el=mount(Risk,{snapshotId:'review-only',simulate:async()=>({quantity:400})},{result:({result})=>h('output',result?`quantity=${result.quantity}`:'not calculated')})
 const fields=el.querySelectorAll('input');const values=['100000','.005','20','18.8','.1']
 for(let i=0;i<fields.length;i++)await input(fields[i],values[i])
 el.querySelector('form').dispatchEvent(new Event('submit',{cancelable:true}));await flush()
 expect(el.querySelector('output').textContent).toContain('400')
 await input(fields[3],'17.8')
 expect(el.querySelector('output').textContent).not.toContain('400')
})
it('screen output must not remain bound to edited but unexecuted conditions',async()=>{
 const el=mount(Screener,{parse:async()=>({schema_version:'screen_dsl.v2',snapshot_id:'review-only',universe_version:'v',filters:[{factor:'return_20d',operator:'gt',value:'0.1'}]}),execute:async()=>({matches:['OLD_MATCH']})},{results:({result})=>h('output',result?JSON.stringify(result):'not screened')})
 await input(el.querySelector('input'),'近20天涨幅超过10%')
 el.querySelector('form').dispatchEvent(new Event('submit',{cancelable:true}));await flush()
 const form=el.querySelectorAll('form')[1],checkbox=form.querySelector('input[type=checkbox]')
 checkbox.checked=true;checkbox.dispatchEvent(new Event('change'));await flush()
 form.dispatchEvent(new Event('submit',{cancelable:true}));await flush()
 expect(el.querySelector('output').textContent).toContain('OLD_MATCH')
 await input(form.querySelector('input[aria-label="阈值"]'),'0.9')
 expect(form.querySelector('button').disabled).toBe(true)
 expect(el.querySelector('output').textContent).not.toContain('OLD_MATCH')
})

import {reactive} from 'vue'
import {vi} from 'vitest'
function deferred(){let resolve,reject;const promise=new Promise((r,j)=>{resolve=r;reject=j});return {promise,resolve,reject}}
async function fillRisk(el){const values=['100000','.005','20','18.8','.1'];const fields=el.querySelectorAll('input');for(let i=0;i<fields.length;i++)await input(fields[i],values[i])}
const riskSlot={result:({result})=>h('output',result?JSON.stringify(result):'not calculated')}
const draft=()=>({schema_version:'screen_dsl.v2',snapshot_id:'review-only',universe_version:'v',filters:[{factor:'return_20d',operator:'gt',value:'0.1'}]})
async function readyScreen(el){await input(el.querySelector('input'),'近20天涨幅超过10%');el.querySelector('form').dispatchEvent(new Event('submit',{cancelable:true}));await flush();const form=el.querySelectorAll('form')[1];const checkbox=form.querySelector('input[type=checkbox]');checkbox.checked=true;checkbox.dispatchEvent(new Event('change'));await flush();return form}

it('snapshot switches invalidate risk output without resending',async()=>{
 const simulate=vi.fn(async()=>({quantity:400})),props=reactive({snapshotId:'first',simulate})
 const el=mount(Risk,props,riskSlot);await fillRisk(el);el.querySelector('form').dispatchEvent(new Event('submit',{cancelable:true}));await flush()
 expect(el.textContent).toContain('400');props.snapshotId='second';await flush()
 expect(el.querySelector('output').textContent).not.toContain('400');expect(simulate).toHaveBeenCalledTimes(1)
})
it('risk edits during a request reject its late quantity',async()=>{
 const pending=deferred();const el=mount(Risk,{snapshotId:'same',simulate:()=>pending.promise},riskSlot);await fillRisk(el)
 el.querySelector('form').dispatchEvent(new Event('submit',{cancelable:true}));await flush();await input(el.querySelectorAll('input')[3],'17.8')
 pending.resolve({quantity:400});await flush();expect(el.querySelector('output').textContent).not.toContain('400')
})
it('out of order risk responses cannot overwrite the new scenario',async()=>{
 const first=deferred(),second=deferred(),simulate=vi.fn().mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)
 const el=mount(Risk,{snapshotId:'same',simulate},riskSlot);await fillRisk(el)
 el.querySelector('form').dispatchEvent(new Event('submit',{cancelable:true}));await flush();await input(el.querySelectorAll('input')[3],'17.8')
 el.querySelector('form').dispatchEvent(new Event('submit',{cancelable:true}));await flush();second.resolve({quantity:100});await flush();first.resolve({quantity:400});await flush()
 expect(el.querySelector('output').textContent).toContain('100');expect(el.querySelector('output').textContent).not.toContain('400')
 expect(simulate.mock.calls[0][0].invalidation).toBe('18.8');expect(simulate.mock.calls[1][0].invalidation).toBe('17.8')
})
it('second risk calculation failure clears the preceding quantity',async()=>{
 const simulate=vi.fn().mockResolvedValueOnce({quantity:400}).mockRejectedValueOnce(new Error('fail'))
 const el=mount(Risk,{snapshotId:'same',simulate},riskSlot);await fillRisk(el)
 el.querySelector('form').dispatchEvent(new Event('submit',{cancelable:true}));await flush();el.querySelector('form').dispatchEvent(new Event('submit',{cancelable:true}));await flush()
 expect(el.querySelector('output').textContent).not.toContain('400');expect(el.querySelector('[role=alert]')).toBeTruthy()
})
it('late screener results are rejected after DSL changes, and next execution uses a new key',async()=>{
 const pending=deferred(),execute=vi.fn().mockReturnValueOnce(pending.promise).mockResolvedValueOnce({matches:['NEW']})
 const el=mount(Screener,{parse:async()=>draft(),execute},{results:({result})=>h('output',JSON.stringify(result))})
 const form=await readyScreen(el);form.dispatchEvent(new Event('submit',{cancelable:true}));await flush()
 await input(form.querySelector('input[aria-label="阈值"]'),'0.9');pending.resolve({matches:['OLD_MATCH']});await flush()
 expect(el.querySelector('output').textContent).not.toContain('OLD_MATCH');expect(execute).toHaveBeenCalledTimes(1)
 const checkbox=form.querySelector('input[type=checkbox]');checkbox.checked=true;checkbox.dispatchEvent(new Event('change'));await flush()
 form.dispatchEvent(new Event('submit',{cancelable:true}));await flush()
 expect(execute.mock.calls[0][1]).not.toBe(execute.mock.calls[1][1]);expect(execute.mock.calls[0][0].filters[0].value).toBe('0.1')
 expect(el.querySelector('output').textContent).toContain('NEW')
})
it('late parse output cannot resurrect conditions for a different question',async()=>{
 const pending=deferred();const el=mount(Screener,{parse:()=>pending.promise,execute:vi.fn()},{})
 await input(el.querySelector('input'),'旧条件');el.querySelector('form').dispatchEvent(new Event('submit',{cancelable:true}));await flush()
 await input(el.querySelector('input'),'新条件');pending.resolve(draft());await flush()
 expect(el.querySelectorAll('form')).toHaveLength(1)
})
