<template>
 <main class="decision-v2">
  <slot name="quote" />
  <slot name="quant-summary" />
  <slot name="positions" />
  <QuantHealth :dimensions="dimensions"><template #radar="scope"><slot name="radar" v-bind="scope" /></template></QuantHealth>
  <slot name="events-and-counter-evidence" />
  <slot name="user-risk-budget" />
  <slot name="evidence" />
 </main>
</template>
<script setup lang="ts">
import QuantHealth from './QuantHealth.vue'
defineProps<{dimensions:{id:string;label:string;score:number|null;complete:boolean;reason?:string}[]}>()
</script>
<style scoped>.decision-v2{display:grid;gap:16px;max-width:1100px;margin:auto;padding:16px;padding-bottom:calc(var(--mobile-nav-height,56px) + env(safe-area-inset-bottom) + 24px)}</style>
