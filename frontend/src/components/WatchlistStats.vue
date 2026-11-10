<template>
  <div class="ws-grid">
    <div v-for="stat in stats" :key="stat.label" class="ws-card" :class="stat.tone">
      <span class="ws-icon" aria-hidden="true">
        <svg width="17" height="17" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.55" stroke-linecap="round" stroke-linejoin="round">
          <path :d="stat.icon" />
        </svg>
      </span>
      <div>
        <div class="ws-label">{{ t(stat.label) }}</div>
        <div class="ws-value">{{ stat.value }}</div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from '../utils/i18n.js'

const { t } = useI18n()
const props = defineProps({ items: { type: Array, default: () => [] } })

const quotes = computed(() => props.items.filter(item =>
  item.quote_status !== 'failed' && item.change_pct != null && Number.isFinite(Number(item.change_pct))
))
const stats = computed(() => [
  { label: 'wl_stat_total', value: props.items.length, tone: 'ws-blue', icon: 'M4 5h12M4 10h12M4 15h12' },
  { label: 'wl_stat_up', value: quotes.value.length ? quotes.value.filter(item => item.change_pct > 0).length : '—', tone: 'ws-up', icon: 'M4 14 9 9l3 2 4-6m-5 0h5v5' },
  { label: 'wl_stat_down', value: quotes.value.length ? quotes.value.filter(item => item.change_pct < 0).length : '—', tone: 'ws-down', icon: 'm4 6 5 5 3-2 4 6m-5 0h5v-5' },
  { label: 'wl_stat_report', value: props.items.filter(item => item.latest_report != null).length, tone: 'ws-teal', icon: 'M5 3h7l3 3v11H5zM8 9h4m-4 4h4' },
])
</script>

<style scoped>
.ws-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
.ws-card {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
  padding: 13px 15px;
  border: 1px solid var(--border);
  border-radius: 15px;
  background: var(--surface);
}
.ws-icon {
  display: grid;
  place-items: center;
  width: 38px;
  height: 38px;
  flex: 0 0 38px;
  border-radius: 11px;
  color: var(--accent);
  background: var(--status-info-bg);
}
.ws-up .ws-icon { color: var(--danger); background: var(--status-up-bg); }
.ws-down .ws-icon { color: var(--success); background: var(--status-down-bg); }
.ws-teal .ws-icon { color: var(--success); background: var(--status-down-bg); }
.ws-label { color: var(--muted); font-size: 12px; line-height: 1.25; }
.ws-value { margin-top: 3px; color: var(--text); font-size: 25px; font-weight: 690; line-height: 1.1; font-variant-numeric: tabular-nums; }

@media (max-width: 640px) {
  .ws-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 9px; }
  .ws-card { padding: 10px; gap: 8px; }
  .ws-icon { width: 33px; height: 33px; flex-basis: 33px; }
  .ws-value { font-size: 22px; }
}
</style>
