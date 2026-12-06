import {createApp,nextTick,h} from 'vue'
import {createMemoryHistory,createRouter} from 'vue-router'
import {afterEach,expect,it,vi} from 'vitest'
import Badge from '../components/v2/DataStatusBadge.vue'
import Module from '../components/v2/ModuleContainer.vue'
import Launcher from '../components/v2/AssistantLauncher.vue'
import Health from '../components/v2/QuantHealth.vue'
import Screener from '../components/v2/ScreenerWorkbench.vue'
import Market from '../components/v2/MarketWorkbench.vue'
import Navigation from '../components/v2/ContextNavigation.vue'
import PositionRuler from '../components/v2/PositionRuler.vue'
import DecisionDetail from '../components/v2/DecisionDetail.vue'
import Risk from '../components/v2/RiskBudgetCalculator.vue'
import {newTurn,pageContext,postTurn,resumeTurn} from '../api/aiEngineV2.ts'
const apps=[]
afterEach(()=>{apps.splice(0).forEach(a=>a.unmount());vi.unstubAllGlobals()})
async function flush(){for(let i=0;i<8;i++)await nextTick()}
function mount(component,props={},slots={}){const el=document.createElement('div');const app=createApp({render:()=>h(component,props,slots)});app.mount(el);apps.push(app);return el}
const packet={schema_version:'standard_data_packet.v2',snapshot_id:'synthetic',entity_id:'industry_scope',trade_date:'2026-11-23',source_time:null,fetch_time:'2026-11-24T00:00:00Z',available_time:'2026-11-23T08:00:00Z',as_of:'2026-11-24T00:00:00Z',coverage_ratio:{valid:9,eligible:31,scope_label:'行业'},trading_status:'closed',freshness:'eod_current',completeness:'partial',execution_status:'succeeded',answer_completeness:'partial',model_status:'disabled',degrade_reason:[],evidence_refs:[],source_revision:'synthetic-v1',data:null}
it('renders independent trading/freshness/coverage without claiming completion',()=>{
 const el=mount(Badge,{packet});expect(el.textContent).toContain('已覆盖 9/31 行业');expect(el.textContent).toContain('收盘快照');expect(el.textContent).toContain('已收盘');expect(el.textContent).toContain('部分资料')
})
it('a missing daily module does not hide sibling quote content',()=>{
 const el=mount({render:()=>h('div',[h(Module,{title:'报价',available:true},()=>h('p','已核对报价')),h(Module,{title:'日线',available:false,reason:'日线读取超时'})])})
 expect(el.textContent).toContain('已核对报价');expect(el.textContent).toContain('日线读取超时')
})
it('launcher starts compact, reserves space and transmits only context references',async()=>{
 const open=vi.fn();const context=pageContext({entity_id:'CN/SSE/688146',snapshot_id:'snapshot',filter_task_id:'filter',price:888.88})
 const el=mount(Launcher,{context,onOpen:open});expect(document.documentElement.style.getPropertyValue('--assistant-rail-width')).toBe('48px')
 el.querySelector('.collapse').click();await flush();expect(document.documentElement.style.getPropertyValue('--assistant-rail-width')).toBe('112px')
 el.querySelector('.launch').click();expect(open).toHaveBeenCalledWith(context);expect(context).not.toHaveProperty('price')
})
it('does not render a radar with insufficient complete dimensions or invent missing scores',()=>{
 const radar=vi.fn(()=>h('div','radar'))
 const el=mount(Health,{dimensions:[{id:'t',label:'技术',score:60,complete:true},{id:'f',label:'基本',score:null,complete:false}]},{radar})
 expect(radar).not.toHaveBeenCalled();expect(el.textContent).toContain('N/A');expect(el.querySelectorAll('progress').length).toBe(1)
})
it('market does not draw a funding chart when funding data is unavailable',()=>{
 const funds=vi.fn(()=>h('div','funding chart'))
 const el=mount(Market,{breadth:packet,benchmark:packet,industries:packet,funds:packet},{funds})
 expect(funds).not.toHaveBeenCalled();expect(el.textContent).not.toContain('funding chart')
})
it('uses the requested four primary destinations with account separate',async()=>{
 const router=createRouter({history:createMemoryHistory(),routes:[{path:'/:pathMatch(.*)*',component:{render(){return null}}}]});await router.push('/');await router.isReady()
 const el=document.createElement('div');const app=createApp(Navigation);app.use(router);app.mount(el);apps.push(app)
 expect([...el.querySelector('nav').querySelectorAll('a')].map(a=>a.textContent)).toEqual(['看盘','选股','自选','研究记录'])
})
it('natural language parsing never executes without explicit confirmation',async()=>{
 const parse=vi.fn(async()=>({schema_version:'screen_dsl.v2',snapshot_id:'s',universe_version:'v',filters:[{factor:'return_20d',operator:'gt',value:'0.1'}]}));const execute=vi.fn()
 const el=mount(Screener,{parse,execute});const input=el.querySelector('input');input.value='近20天涨幅超过10%';input.dispatchEvent(new Event('input'));await flush()
 el.querySelector('form').dispatchEvent(new Event('submit',{cancelable:true}));await flush()
 expect(parse).toHaveBeenCalledOnce();expect(execute).not.toHaveBeenCalled()
 expect(el.querySelectorAll('form')[1].querySelector('button').disabled).toBe(true)
})
it('transport keeps a turn key for retries and resumes with GET only',async()=>{
 vi.stubGlobal('fetch',vi.fn(async()=>new Response('{}')))
 const ticket=newTurn({conversation_id:'session',query:'行业排名',expected_context_revision:0,page_context:null})
 await postTurn(ticket,'synthetic-token');await postTurn(ticket,'synthetic-token');await resumeTurn('run','synthetic-token','run:2')
 expect(fetch.mock.calls[0][1].headers['Idempotency-Key']).toBe(fetch.mock.calls[1][1].headers['Idempotency-Key'])
 expect(fetch.mock.calls[2][1].method).toBe('GET');expect(fetch.mock.calls[2][1]).not.toHaveProperty('body')
})

it('risk calculator never invents missing user parameters',()=>{
 const simulate=vi.fn();const el=mount(Risk,{snapshotId:'synthetic',simulate})
 expect([...el.querySelectorAll('input')].every(i=>i.value==='')).toBe(true)
 expect(el.querySelector('button').disabled).toBe(true);expect(simulate).not.toHaveBeenCalled()
})
it('manual recovery of a lost screener response keeps the same execution key',async()=>{
 const parse=vi.fn(async()=>({schema_version:'screen_dsl.v2',snapshot_id:'s',universe_version:'v',filters:[{factor:'return_20d',operator:'gt',value:'0.1'}]}))
 const execute=vi.fn().mockRejectedValueOnce(new Error('lost')).mockResolvedValueOnce({task_id:'original'})
 const el=mount(Screener,{parse,execute});const input=el.querySelector('input');input.value='近20天涨幅超过10%';input.dispatchEvent(new Event('input'));await flush()
 el.querySelector('form').dispatchEvent(new Event('submit',{cancelable:true}));await flush()
 const confirm=el.querySelectorAll('form')[1];const checkbox=confirm.querySelector('input[type=checkbox]');checkbox.checked=true;checkbox.dispatchEvent(new Event('change'));await flush()
 confirm.dispatchEvent(new Event('submit',{cancelable:true}));await flush();expect(execute).toHaveBeenCalledTimes(1)
 confirm.dispatchEvent(new Event('submit',{cancelable:true}));await flush();expect(execute).toHaveBeenCalledTimes(2)
 expect(execute.mock.calls[0][1]).toBe(execute.mock.calls[1][1])
})

it('position ruler uses server offsets and decision shell preserves evidence slot',()=>{
 const el=mount(PositionRuler,{points:[{id:'s',label:'参考下界',display_value:'10.00元',offset_percent:20},{id:'missing',label:'未知位置',display_value:'N/A',offset_percent:null}],basisLabel:'名义价格',tradeDate:'2026-11-23'})
 expect(el.querySelectorAll('.mark')).toHaveLength(1);expect(el.textContent).toContain('N/A')
 const decision=mount(DecisionDetail,{dimensions:[]},{evidence:()=>h('p','原件证据')})
 expect(decision.textContent).toContain('原件证据')
})
