<template>
  <component :is="tag">
    <template v-if="presented.original">
      <span class="original-language" v-text="ORIGINAL_TEXT_LABEL"></span>
      <span lang="zh-CN" v-text="presented.text"></span>
    </template>
    <span v-else v-text="presented.text"></span>
  </component>
</template>

<script setup>
import { computed } from 'vue'
import { englishPresentation, ORIGINAL_TEXT_LABEL } from '../utils/englishPresentation.js'

const props = defineProps({ text: { type: String, default: '' }, tag: { type: String, default: 'span' } })
const presented = computed(() => englishPresentation(props.text))
</script>

<style scoped>
.original-language { color: var(--text-secondary); font-size: 0.85em; margin-inline-end: 0.5em; }
</style>
