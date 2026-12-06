<template>
 <section aria-label="用户风险预算测算">
  <h2>风险预算测算</h2><p>按你设定的情景计算，不预设仓位或风险比例。</p>
  <form @submit.prevent="calculate">
   <label v-for="item in fields" :key="item.key">{{item.label}}<input v-model="form[item.key]" inputmode="decimal" maxlength="32" required /></label>
   <button :disabled="busy||fields.some(f=>!form[f.key].trim())">按我的参数测算</button>
  </form>
  <p v-if="error" role="alert">{{error}}</p><slot name="result" :result="result" />
  <p>失效价格不保证能成交，跳空及流动性不足可能扩大实际损失。</p>
 </section>
</template>
<script setup lang="ts">
import { reactive,ref,watch,onBeforeUnmount } from 'vue'
const props=defineProps<{snapshotId:string;simulate:(input:Record<string,string>)=>Promise<unknown>}>()
const fields=[{key:'capital',label:'研究资金（元）'},{key:'risk_fraction',label:'情景风险比例（比值）'},{key:'entry',label:'用户拟入场价（元）'},{key:'invalidation',label:'用户失效价（元）'},{key:'max_weight',label:'单股资金占用上限（比值）'}]
const form=reactive<Record<string,string>>(Object.fromEntries(fields.map(f=>[f.key,''])))
const busy=ref(false),error=ref(''),result=ref<unknown>(null)
let generation=0
function inputKey(){return JSON.stringify({...form,snapshot_id:props.snapshotId})}
function invalidate(){generation++;result.value=null;error.value='';busy.value=false}
watch([form,()=>props.snapshotId],invalidate,{deep:true,flush:'sync'})
onBeforeUnmount(invalidate)
async function calculate(){
 if(busy.value||fields.some(f=>!form[f.key].trim()))return
 const request={...form,snapshot_id:props.snapshotId},key=inputKey(),ticket=++generation
 busy.value=true;result.value=null;error.value=''
 try{
  const response=await props.simulate(request)
  if(ticket===generation&&key===inputKey())result.value=response
 }catch{
  if(ticket===generation){result.value=null;error.value='参数、行情或规则未通过核验，未生成数量。'}
 }finally{if(ticket===generation)busy.value=false}
}
</script>
