<template>
  <div class="quote-timing">
    <span>{{ t(`quote_data_${dataState}`) }}</span>
    <span>{{ displayTime }}</span>
    <span v-if="source">{{ source }}</span>
    <span>{{ t(`quote_trade_${tradeStatus}`) }}</span>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from '../utils/i18n.js'

const props = defineProps({
  quote: { type: Object, default: null },
  provider: { type: String, default: '' },
})
const { t } = useI18n()
const dataState = computed(() => props.quote?.data_state || (props.quote?.quote_stale ? 'stale' : 'unavailable'))
const tradeStatus = computed(() => props.quote?.trade_status || 'unknown')
const source = computed(() => props.provider || props.quote?.provider || props.quote?.quote_provider)
const displayTime = computed(() => {
  const time = props.quote?.as_of
  if (!time) return t('quote_time_unknown')
  if (props.quote.time_precision === 'timestamp') return `${time.slice(0, 10)} ${time.slice(11, 16)}`
  return time.slice(0, 10)
})
</script>

<style scoped>
.quote-timing { display: flex; flex-wrap: wrap; gap: 2px 8px; color: var(--muted); font-size: 12px; }
.quote-timing span + span::before { content: '·'; margin-right: 8px; }
</style>
