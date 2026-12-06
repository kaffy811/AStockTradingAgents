<template>
 <section aria-label="双模选股工作台">
  <h1>选股</h1><p>先核对条件，再执行筛选。</p>
  <form @submit.prevent="preview"><label>自然语言条件<input v-model="query" maxlength="512" /></label><button :disabled="busy||!query.trim()">解析条件</button></form>
  <p v-if="error" role="alert">{{error}}</p>
  <form v-if="draft" @submit.prevent="confirm">
   <p>当前快照：{{draft.snapshot_id}}</p>
   <div v-for="(f,i) in draft.filters" :key="i">
    <select v-model="f.factor" aria-label="因子"><option value="return_20d">近二十交易日涨幅</option><option value="pe_ttm">正值市盈率</option><option value="close_above_ma20">收盘高于均线</option><option value="large_order_net_5d">大单口径合计</option></select>
    <select v-model="f.operator" aria-label="比较"><option value="gt">大于</option><option value="ge">不小于</option><option value="lt">小于</option><option value="le">不大于</option></select>
    <input v-model="f.value" aria-label="阈值" inputmode="decimal" />
   </div>
   <label><input v-model="confirmed" type="checkbox" />已核对数据范围与条件</label><button :disabled="!confirmed||busy">确认执行</button>
  </form>
  <slot name="results" :result="result" />
 </section>
</template>
<script setup lang="ts">
import { ref,watch,onBeforeUnmount } from 'vue'
import type { ScreenDSL } from '../../types/aiEngineV2'
const props=defineProps<{parse:(query:string)=>Promise<ScreenDSL>;execute:(dsl:ScreenDSL,key:string)=>Promise<unknown>}>()
let executionKey:string|null=null
const query=ref(''),draft=ref<ScreenDSL|null>(null),confirmed=ref(false),busy=ref(false),error=ref(''),result=ref<unknown>(null)
let generation=0
function invalidate(){generation++;confirmed.value=false;executionKey=null;result.value=null;error.value='';busy.value=false}
// Synchronous invalidation also rejects responses arriving before nextTick.
watch(draft,invalidate,{deep:true,flush:'sync'})
watch(query,()=>{invalidate();draft.value=null},{flush:'sync'})
onBeforeUnmount(invalidate)
async function preview(){
 if(busy.value)return
 invalidate();draft.value=null
 const ticket=++generation,question=query.value
 busy.value=true
 try{
  const response=await props.parse(question)
  if(ticket===generation&&question===query.value)draft.value=JSON.parse(JSON.stringify(response))
 }catch{if(ticket===generation)error.value='暂未取得可执行条件，请检查范围或改用明确条件。'}
 finally{if(ticket===generation)busy.value=false}
}
async function confirm(){
 if(!confirmed.value||!draft.value||busy.value)return
 const request=JSON.parse(JSON.stringify(draft.value)),signature=JSON.stringify(request),ticket=++generation
 const key=executionKey??=crypto.randomUUID()
 busy.value=true;result.value=null;error.value=''
 try{
  const response=await props.execute(request,key)
  if(ticket===generation&&signature===JSON.stringify(draft.value))result.value=response
 }catch{if(ticket===generation){result.value=null;error.value='请求未确认完成；请按原任务查询状态，避免重复执行。'}}
 finally{if(ticket===generation)busy.value=false}
}
</script>
