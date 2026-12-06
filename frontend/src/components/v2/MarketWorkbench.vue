<template>
 <main class="workbench-v2">
  <slot name="search" />
  <ModuleContainer title="市场广度" :available="!!breadth.data" :reason="breadth.degrade_reason.join('；')">
   <template #status><DataStatusBadge :packet="breadth" /></template>
   <div v-if="segments.length" class="breadth-bar" role="img" aria-label="合格样本涨跌分布"><span v-for="s in segments" :key="s.kind" :class="s.kind" :style="{width:s.width}" /></div>
   <p>上涨 {{breadth.data?.up}} · 下跌 {{breadth.data?.down}} · 持平 {{breadth.data?.flat}}</p>
   <p>量能对比：{{breadth.data?.volume_comparison??'尚未核验'}}</p>
   <p>分母以本模块合格样本为准；不由热门股推算全市场。</p>
  </ModuleContainer>
  <ModuleContainer title="沪深三百背景" :available="!!benchmark.data" :reason="benchmark.degrade_reason.join('；')">
   <template #status><DataStatusBadge :packet="benchmark" /></template><slot name="benchmark" :packet="benchmark" />
  </ModuleContainer>
  <ModuleContainer title="行业样本等权表现" :available="!!industries.data" :reason="industries.degrade_reason.join('；')">
   <template #status><DataStatusBadge :packet="industries" /></template><slot name="industries" :packet="industries" />
  </ModuleContainer>
  <ModuleContainer v-if="funds?.data" title="资金口径" :available="true"><slot name="funds" :packet="funds" /></ModuleContainer>
  <slot name="watchlist" />
 </main>
</template>
<script setup lang="ts">
import {computed} from 'vue'
import DataStatusBadge from './DataStatusBadge.vue'
import ModuleContainer from './ModuleContainer.vue'
import type { StandardDataPacket } from '../../types/aiEngineV2'
const props=defineProps<{breadth:StandardDataPacket<{up:number;down:number;flat:number;volume_comparison:string|null}>;benchmark:StandardDataPacket<unknown>;industries:StandardDataPacket<unknown>;funds?:StandardDataPacket<unknown>}>()
// Geometry only; displayed counts and volume comparison remain server facts.
const segments=computed(()=>{const d=props.breadth.data;if(!d)return [];const total=d.up+d.down+d.flat;if(total<=0||![d.up,d.down,d.flat].every(x=>Number.isInteger(x)&&x>=0))return [];return [{kind:'up',width:`${d.up/total*100}%`},{kind:'down',width:`${d.down/total*100}%`},{kind:'flat',width:`${d.flat/total*100}%`}]})
</script>
<style scoped>.breadth-bar{display:flex;height:12px;border-radius:6px;overflow:hidden;margin:12px 0}.up{background:#b84c59}.down{background:#3e8b78}.flat{background:#a6adba}.workbench-v2{display:grid;gap:16px;max-width:1200px;margin:auto;padding:16px;padding-bottom:calc(var(--mobile-nav-height,56px) + env(safe-area-inset-bottom) + 24px)}</style>
