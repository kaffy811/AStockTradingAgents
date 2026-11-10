<template>
  <div class="wt-card">

    <!-- ── Action row ─────────────────────────────────────────────────────────── -->
    <div class="wt-actions">
      <button
        type="button" class="btn btn-secondary btn-sm wt-btn" :aria-expanded="filtersOpen"
        aria-controls="watchlist-filters" @click="filtersOpen = !filtersOpen"
      >
        <svg width="15" height="15" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">
          <path d="M3 5h14M6 10h8m-5 5h2" stroke-linecap="round" />
        </svg>
        {{ t('wl_filter_sort') }}
        <span v-if="activeCount" class="wt-filter-count">{{ activeCount }}</span>
      </button>

      <!-- Bulk mode: off -->
      <template v-if="!bulkMode">
        <button class="btn btn-secondary btn-sm wt-btn" @click="emit('toggle-bulk')">
          {{ t('wl_tb_bulk') }}
        </button>
      </template>

      <!-- Bulk mode: on -->
      <template v-else>
        <span class="wt-selected-count">{{ t('wl_tb_selected', { count: selectedCount }) }}</span>
        <button class="btn btn-secondary btn-sm wt-btn" @click="emit('clear-selection')">
          {{ t('wl_tb_clear_sel') }}
        </button>
        <button
          class="btn btn-sm btn-compare wt-btn"
          :disabled="selectedCount < 2 || selectedCount > 4"
          :title="selectedCount < 2 ? t('wl_tb_cmp_min') : selectedCount > 4 ? t('wl_tb_cmp_max') : ''"
          @click="emit('compare')"
        >
          {{ t('wl_tb_compare') }}
        </button>
        <button
          class="btn btn-sm btn-danger wt-btn"
          :disabled="selectedCount === 0"
          @click="emit('batch-delete')"
        >
          {{ t('wl_tb_batch_del') }}
        </button>
        <button class="btn btn-secondary btn-sm wt-btn" @click="emit('toggle-bulk')">
          {{ t('wl_tb_exit_bulk') }}
        </button>
      </template>

      <!-- Refresh -->
      <button
        class="btn btn-secondary btn-sm wt-btn wt-refresh"
        :disabled="loading"
        @click="emit('refresh')"
      >
        <span v-if="loading" class="spinner spinner--sm"></span>
        <span v-else>{{ t('wl_tb_refresh') }}</span>
      </button>

    </div>

    <!-- ── Filter row ─────────────────────────────────────────────────────────── -->
    <div v-show="filtersOpen" id="watchlist-filters" class="wt-filters">

      <!-- Market -->
      <div v-if="hasOtherMarket" class="form-group wt-fg">
        <label class="wt-label">{{ t('wl_tb_market') }}</label>
        <select
          :value="filters.market"
          :aria-label="t('wl_tb_market')"
          class="wt-select"
          @change="patchFilter('market', $event.target.value)"
        >
          <option value="">{{ t('rpt_flt_all') }}</option>
          <option value="CN">CN</option>
          <option value="HK">HK</option>
        </select>
      </div>

      <!-- Direction -->
      <div class="form-group wt-fg">
        <label class="wt-label">{{ t('wl_tb_change') }}</label>
        <select
          :value="filters.direction"
          :aria-label="t('wl_tb_change')"
          class="wt-select"
          @change="patchFilter('direction', $event.target.value)"
        >
          <option value="">{{ t('rpt_flt_all') }}</option>
          <option value="up">{{ t('wl_tb_up_only') }}</option>
          <option value="down">{{ t('wl_tb_down_only') }}</option>
          <option value="unavail">{{ t('wl_tb_unavail') }}</option>
        </select>
      </div>

      <!-- Industry -->
      <div v-if="industries.length > 0" class="form-group wt-fg">
        <label class="wt-label">{{ t('wl_tb_industry') }}</label>
        <select
          :value="filters.industry"
          :aria-label="t('wl_tb_industry')"
          class="wt-select"
          @change="patchFilter('industry', $event.target.value)"
        >
          <option value="">{{ t('rpt_flt_all') }}</option>
          <option v-for="n in industries" :key="n" :value="n">{{ n }}</option>
        </select>
      </div>

      <!-- Report filter -->
      <div class="form-group wt-fg">
        <label class="wt-label">{{ t('wl_tb_report') }}</label>
        <select
          :value="filters.reportFilter"
          :aria-label="t('wl_tb_report')"
          class="wt-select"
          @change="patchFilter('reportFilter', $event.target.value)"
        >
          <option value="">{{ t('rpt_flt_all') }}</option>
          <option value="has">{{ t('wl_tb_has_report') }}</option>
          <option value="none">{{ t('wl_tb_no_report') }}</option>
        </select>
      </div>

      <!-- Sort -->
      <div class="form-group wt-fg">
        <label class="wt-label">{{ t('wl_tb_sort') }}</label>
        <select
          :value="sortKey"
          :aria-label="t('wl_tb_sort')"
          class="wt-select"
          @change="emit('update:sortKey', $event.target.value)"
        >
          <option value="default">{{ t('wl_tb_sort_time') }}</option>
          <option value="change_desc">{{ t('wl_tb_sort_chg_desc') }}</option>
          <option value="change_asc">{{ t('wl_tb_sort_chg_asc') }}</option>
          <option value="symbol">{{ t('wl_tb_sort_symbol') }}</option>
          <option value="name">{{ t('wl_tb_sort_name') }}</option>
        </select>
      </div>

    </div>



  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useI18n } from '../utils/i18n.js'

const { t } = useI18n()

const props = defineProps({
  filters: {
    type: Object,
    default: () => ({ market: '', direction: '', industry: '', reportFilter: '' }),
  },
  sortKey:        { type: String,  default: 'default' },
  bulkMode:       { type: Boolean, default: false },
  selectedCount:  { type: Number,  default: 0 },
  industries:     { type: Array,   default: () => [] },
  loading:        { type: Boolean, default: false },
  hasOtherMarket: { type: Boolean, default: false },
})

const filtersOpen = ref(false)
const activeCount = computed(() => Object.values(props.filters).filter(Boolean).length + Number(props.sortKey !== 'default'))

const emit = defineEmits([
  'update:filters',
  'update:sortKey',
  'toggle-bulk',
  'clear-selection',
  'batch-delete',
  'compare',
  'refresh',
])

function patchFilter(key, value) {
  emit('update:filters', { ...props.filters, [key]: value })
}
</script>

<style scoped>
.wt-card { display: grid; gap: 10px; padding: 10px 20px 12px; }
.wt-filters { display: grid; grid-template-columns: repeat(auto-fit, minmax(115px, 1fr)); gap: 10px; padding: 12px; border: 1px solid var(--border); border-radius: 12px; background: var(--surface2); }
.wt-fg { min-width: 0; gap: 4px; }
.wt-label { font-size: 12px; font-weight: 600; }
.wt-fg .wt-select { min-width: 0; width: 100%; min-height: 38px; background: var(--surface); border-radius: 8px; }
.wt-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 7px; }
.wt-btn { display: inline-flex; align-items: center; gap: 5px; min-height: 40px; padding-inline: 11px; border-radius: 999px; }
.wt-btn:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.wt-filter-count { background: var(--status-info-bg); color: var(--accent); border-radius: 50%; min-width: 17px; text-align: center; }
.wt-refresh { margin-left: auto; }
.wt-selected-count { font-size: 13px; font-weight: 600; color: var(--text); }
.btn-danger { background: var(--status-up-bg); color: var(--danger); border: 1px solid var(--status-up-ring); }
.btn-danger:hover:not(:disabled) { background: var(--status-up-ring); }
.btn-compare { background: var(--status-info-bg); color: var(--accent); border: 1px solid var(--status-info-ring); }
.btn-compare:hover:not(:disabled) { background: var(--status-info-ring); }
.btn-compare:disabled { opacity: .45; cursor: not-allowed; }
.spinner--sm { width: 13px; height: 13px; border-width: 2px; }
@media (max-width: 540px) {
  .wt-card { padding-inline: 13px; }
  .wt-filters { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .wt-btn { min-height: 44px; }
}
</style>
