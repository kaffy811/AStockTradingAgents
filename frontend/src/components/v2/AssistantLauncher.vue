<template>
  <aside class="v2-assistant" :class="{'is-mini':mini}" aria-label="AI 助理入口">
    <button type="button" class="launch" @click="$emit('open', context)" aria-label="打开 AI 助理">{{ mini?'AI':'AI 助理' }}</button>
    <button type="button" class="collapse" :aria-label="mini?'展开 AI 助理入口':'收起 AI 助理入口'" @click="toggle">{{ mini?'‹':'›' }}</button>
  </aside>
</template>
<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'
import type { PageContext } from '../../types/aiEngineV2'
defineProps<{context:PageContext}>()
defineEmits<{open:[context:PageContext]}>()
const mini=ref(true)
function reserve(){document.documentElement.style.setProperty('--assistant-rail-width',mini.value?'48px':'112px')}
function toggle(){mini.value=!mini.value;reserve()}
reserve()
onBeforeUnmount(()=>document.documentElement.style.removeProperty('--assistant-rail-width'))
</script>
<style scoped>
.v2-assistant{position:fixed;right:max(4px,env(safe-area-inset-right));bottom:calc(var(--mobile-nav-height,56px) + env(safe-area-inset-bottom) + 16px);width:100px;display:flex;z-index:210;background:var(--surface);border:1px solid var(--border);border-radius:12px;box-sizing:border-box}
.v2-assistant.is-mini{width:40px;flex-direction:column}
button{border:0;background:transparent;color:var(--accent);font:inherit;min-height:36px;cursor:pointer}.launch{flex:1}.collapse{font-size:18px}
@media(min-width:641px){.v2-assistant{bottom:24px}}
:global(#app:has(.v2-assistant)){padding-inline-end:var(--assistant-rail-width,48px);box-sizing:border-box}
@media print{.v2-assistant{display:none}}
</style>
