<template>
 <section aria-label="量化体检">
  <h2>量化体检</h2>
  <slot v-if="valid.length>=3" name="radar" :dimensions="valid" />
  <p v-if="valid.length<3">完整维度不足，按分项展示。</p>
  <div v-for="d in dimensions" :key="d.id" class="dimension">
   <span>{{d.label}}</span>
   <progress v-if="complete(d)" :value="d.score!" max="100" :aria-label="d.label" />
   <span v-else>N/A · {{d.reason||'资料不足'}}</span>
  </div>
  <p>分数描述数据特征，不代表上涨概率；缺失维度不参与图形。</p>
 </section>
</template>
<script setup lang="ts">
import { computed } from 'vue'
interface Dimension{id:string;label:string;score:number|null;complete:boolean;reason?:string}
const props=defineProps<{dimensions:Dimension[]}>()
function complete(d:Dimension){return d.complete && typeof d.score==='number' && Number.isFinite(d.score) && d.score>=0 && d.score<=100}
const valid=computed(()=>props.dimensions.filter(complete))
</script>
<style scoped>.dimension{display:grid;grid-template-columns:100px 1fr;gap:12px;margin:12px 0}progress{width:100%}p{font-size:12px;color:var(--muted)}</style>
