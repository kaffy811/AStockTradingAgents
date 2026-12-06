<template>
  <section class="module" :aria-label="title" :aria-busy="loading">
    <header><h2>{{ title }}</h2><slot name="status" /></header>
    <p v-if="loading" role="status">正在读取…</p>
    <slot v-else-if="available" />
    <div v-else class="module-gap">
      <p>{{ reason || '本模块资料暂不可用。' }}</p>
      <button v-if="retry" type="button" @click="$emit('retry')">重试本模块</button>
      <slot name="alternative" />
    </div>
  </section>
</template>
<script setup lang="ts">
defineProps<{title:string;available:boolean;loading?:boolean;reason?:string;retry?:boolean}>()
defineEmits<{retry:[]}>()
</script>
<style scoped>
.module{border:1px solid var(--border);border-radius:14px;padding:16px;background:var(--surface);min-width:0}
header{display:flex;align-items:center;justify-content:space-between;gap:12px}h2{margin:0 0 12px;font-size:16px}.module-gap{color:var(--muted)}
</style>
