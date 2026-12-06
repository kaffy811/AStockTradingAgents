<template>
  <div class="data-status" aria-label="数据状态">
    <span>{{ tradingLabel }}</span>
    <span>{{ freshnessLabel }}</span>
    <span>{{ coverageLabel }}</span>
    <time v-if="packet.trade_date" :datetime="packet.trade_date">{{ packet.trade_date }}</time>
    <span v-if="packet.completeness === 'partial'">部分资料</span>
  </div>
</template>
<script setup lang="ts">
import { computed } from 'vue'
import type { StandardDataPacket } from '../../types/aiEngineV2'
const props = defineProps<{packet:StandardDataPacket<unknown>}>()
const tradingLabel = computed(() => ({preopen:'开市前',auction:'集合竞价',continuous:'交易中',break:'休市间歇',closed:'已收盘',holiday:'非交易日',suspended:'停牌',unknown:'交易状态未确认'}[props.packet.trading_status]))
const freshnessLabel = computed(() => ({live_verified:'已核验实时快照',delayed:'延时快照',eod_current:'收盘快照',stale:'历史快照',unknown:'源时间待确认'}[props.packet.freshness]))
const coverageLabel = computed(() => {
 const c=props.packet.coverage_ratio
 return c.eligible>0 ? `已覆盖 ${c.valid}/${c.eligible} ${c.scope_label}` : '覆盖范围待确认'
})
</script>
<style scoped>
.data-status{display:flex;flex-wrap:wrap;gap:8px;color:var(--muted);font-size:12px}
.data-status span,.data-status time{padding:4px 8px;background:var(--surface2);border-radius:6px}
</style>
