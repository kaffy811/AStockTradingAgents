<template>
 <section aria-label="价格参考标尺">
  <h2>价格参考位置</h2><p>{{basisLabel}} · {{tradeDate}}</p>
  <div v-if="visible.length" class="ruler"><span v-for="p in visible" :key="p.id" :style="{left:`${p.offset_percent}%`}" class="mark" :title="`${p.label} ${p.display_value}`">│</span></div>
  <ul><li v-for="p in points" :key="p.id">{{p.label}}：{{p.display_value}}</li></ul>
  <p>算法参考区间不代表目标价；用户计划价位不保证能够成交。</p>
 </section>
</template>
<script setup lang="ts">
import {computed} from 'vue'
interface Point{id:string;label:string;display_value:string;offset_percent:number|null}
const props=defineProps<{points:Point[];basisLabel:string;tradeDate:string}>()
// Offsets and all financial values come from the server's nominal-price
// conversion. Never mix an adjusted chart with a nominal execution price.
const visible=computed(()=>props.points.filter(p=>typeof p.offset_percent==='number'&&Number.isFinite(p.offset_percent)&&p.offset_percent>=0&&p.offset_percent<=100))
</script>
<style scoped>.ruler{position:relative;height:20px;border-bottom:2px solid var(--border);margin:16px}.mark{position:absolute;bottom:0;color:var(--accent)}li,p{font-size:13px}</style>
