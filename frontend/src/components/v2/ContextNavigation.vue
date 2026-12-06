<template>
 <header class="v2-header">
  <RouterLink to="/">盘晓</RouterLink>
  <nav aria-label="主导航"><RouterLink v-for="t in tabs" :key="t.to" :to="t.to">{{t.label}}</RouterLink></nav>
  <RouterLink to="/me" aria-label="账户">账户</RouterLink>
 </header>
 <nav class="v2-bottom" aria-label="底部导航"><RouterLink v-for="t in tabs" :key="t.to" :to="t.to">{{t.label}}</RouterLink></nav>
</template>
<script setup lang="ts">
import { RouterLink } from 'vue-router'
// /screener is registered only with the accepted screener feature route. This
// component is intentionally not substituted into the existing app yet.
const tabs=[{to:'/',label:'看盘'},{to:'/screener',label:'选股'},{to:'/watchlist',label:'自选'},{to:'/history',label:'研究记录'}]
</script>
<style scoped>
.v2-header{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:16px}.v2-header nav{display:flex;gap:24px}a{text-decoration:none;color:var(--text)}.v2-bottom{display:none}
@media(max-width:640px){.v2-header nav{display:none}.v2-bottom{position:fixed;inset:auto 0 0;display:grid;grid-template-columns:repeat(4,1fr);padding-bottom:env(safe-area-inset-bottom);min-height:var(--mobile-nav-height,56px);background:var(--surface);border-top:1px solid var(--border);z-index:200}.v2-bottom a{padding:14px 4px;text-align:center;font-size:12px}}
</style>
