<template>
  <div class="app-shell watchlist-shell">
    <AppHeader />

    <main class="watchlist-page">
      <section class="wv-hero" aria-labelledby="watchlist-title">
        <svg class="wv-flow" viewBox="0 0 360 176" fill="none" aria-hidden="true">
          <defs>
            <pattern id="watchlist-grid" width="24" height="24" patternUnits="userSpaceOnUse">
              <path d="M24 0H0v24" stroke="#6397f4" stroke-opacity=".24" />
            </pattern>
          </defs>
          <path d="M0 0h360v176H0z" fill="url(#watchlist-grid)" />
          <path d="M18 147h65l36-36h47l44-44h44l39-39h67M105 176l52-52h52l41-41h54l31-31h25" stroke="#5794ff" stroke-opacity=".55" stroke-width="1.5" />
          <path d="M58 176l59-59h32l48-48h35l29-29h44l40-40" stroke="#17adba" stroke-opacity=".66" stroke-width="2" />
          <circle cx="117" cy="117" r="4" fill="#16a5b8" />
          <circle cx="197" cy="69" r="4" fill="#16a5b8" />
          <circle cx="293" cy="28" r="4" fill="#4788ff" />
          <circle cx="250" cy="83" r="4" fill="#4788ff" />
        </svg>
        <div class="wv-hero-copy">
          <span class="wv-kicker"><i aria-hidden="true"></i>{{ t('wl_overview_kicker') }}</span>
          <h1 id="watchlist-title" class="wv-title">{{ t('wl_title') }}</h1>
          <p class="wv-subtitle">{{ t('wl_subtitle') }}</p>
        </div>
        <button
          ref="addTrigger" type="button" class="wv-primary"
          :aria-expanded="addOpen" aria-controls="watchlist-add"
          :disabled="adding" @click="toggleAdd"
        >
          <svg width="17" height="17" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true">
            <path :d="addOpen ? 'm6 6 8 8m0-8-8 8' : 'M10 4v12M4 10h12'" />
          </svg>
          {{ t(addOpen ? 'wl_del_cancel' : 'wl_add_stock') }}
        </button>
      </section>

      <section id="watchlist-add" v-show="addOpen" class="wv-add-panel" :aria-label="t('wl_add_stock')">
        <div class="wv-add-row">
          <select v-model="form.market" :aria-label="t('input_market_label')" :disabled="adding" @change="clearAddStock">
            <option value="CN">{{ t('input_market_cn') }}</option>
            <option value="HK">{{ t('input_market_hk') }}</option>
          </select>
          <StockSearchBox
            ref="addSearch"
            v-model:symbol="form.symbol"
            :market="form.market"
            :placeholder="form.market === 'CN' ? t('market_home_search') : undefined"
            :empty-label="form.market === 'CN' ? t('market_home_search_empty') : ''"
            :failure-label="t('market_home_search_failed')"
            :disabled="adding"
            @select="onSearchSelect"
            @keydown.enter="handleAdd"
          />
          <button type="button" class="wv-primary" :disabled="adding || !validSymbol" @click="handleAdd">
            {{ t(adding ? 'wl_add_loading' : 'wl_add_btn') }}
          </button>
        </div>
        <ErrorBox :message="addError" />
      </section>

      <WatchlistStats v-if="items.length > 0" :items="items" />

      <section class="wv-list-panel" aria-labelledby="watchlist-list-title" :aria-busy="loading">
        <div class="wv-list-heading">
          <h2 id="watchlist-list-title">{{ t('wl_list_heading') }}</h2>
          <span v-if="items.length" class="wv-count">{{ filteredItems.length }} / {{ items.length }}</span>
        </div>
        <WatchlistToolbar
          v-if="items.length > 0"
          v-model:filters="filters"
          v-model:sortKey="sortKey"
          :bulk-mode="bulkMode"
          :selected-count="selectedIds.size"
          :industries="allIndustries"
          :has-other-market="items.some(item => item.market !== 'CN')"
          :loading="loading"
          @toggle-bulk="toggleBulk"
          @clear-selection="selectedIds.clear()"
          @batch-delete="openBatchConfirm"
          @compare="handleCompare"
          @refresh="loadItems"
        />

        <div v-if="batchStatus" class="wv-batch-status" role="status">{{ batchStatus }}</div>
        <div v-if="listError" class="wv-message" role="alert">
          {{ listError }}
          <button type="button" class="wv-link-btn" @click="loadItems">{{ t('market_home_retry') }}</button>
        </div>
        <div v-if="loading && !items.length" class="wv-empty" role="status">
          <span class="spinner"></span> {{ t('wl_loading') }}
        </div>
        <div v-else-if="!loading && !listError && !items.length" class="wv-empty">
          <p>{{ t('wl_empty') }}</p>
          <button type="button" class="wv-link-btn" @click="openAdd">{{ t('wl_add_stock') }}</button>
        </div>
        <div v-else-if="!loading && items.length && !filteredItems.length" class="wv-empty">
          {{ t('wl_no_results') }}
          <button type="button" class="wv-link-btn" @click="resetFilters">{{ t('wl_clear_filter') }}</button>
        </div>

        <div v-if="filteredItems.length" class="wv-rows">
          <WatchlistStockCard
            v-for="item in filteredItems"
            :key="item.id"
            :item="item"
            :selected="selectedIds.has(item.id)"
            :bulk-mode="bulkMode"
            :is-editing-note="editingNoteId === item.id"
            :edit-note-value="editNoteValue"
            :is-saving-note="savingNoteId === item.id"
            :note-error="editingNoteId === item.id ? noteError : ''"
            @toggle-select="toggleSelect(item.id)"
            @detail="goDetail(item)"
            @analyze="goAnalyze(item)"
            @history="goHistory(item)"
            @delete="handleDelete(item)"
            @edit-note="startEditNote(item)"
            @update:editNoteValue="editNoteValue = $event"
            @save-note="saveNote(item)"
            @cancel-note="cancelEditNote"
          />
        </div>
      </section>
    </main>
  </div>

  <!-- ── Single delete confirm ──────────────────────────────────────────────── -->
  <ConfirmDialog
    v-model="confirmOpen"
    :title="t('wl_del_title')"
    :message="t('wl_del_msg')"
    :confirm-text="t('wl_del_btn')"
    :cancel-text="t('wl_del_cancel')"
    :danger="true"
    :loading="deleteLoading"
    @confirm="doDelete"
    @cancel="cancelDelete"
  />

  <!-- ── Batch delete confirm ───────────────────────────────────────────────── -->
  <ConfirmDialog
    v-model="batchConfirmOpen"
    :title="t('wl_batch_del_title')"
    :message="t('wl_batch_del_msg', { n: selectedIds.size })"
    :confirm-text="t('wl_del_btn')"
    :cancel-text="t('wl_del_cancel')"
    :danger="true"
    :loading="batchDeleting"
    @confirm="doBatchDelete"
    @cancel="batchConfirmOpen = false"
  />
</template>

<script setup>
import { ref, reactive, computed, onMounted, nextTick } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useI18n } from '../utils/i18n.js'

const { t } = useI18n()
import {
  listWatchlist,
  addWatchlist,
  deleteWatchlist,
  patchWatchlist,
  getWatchlistEnriched,
} from '../api/watchlist.js'
import AppHeader         from '../components/AppHeader.vue'
import ErrorBox          from '../components/ErrorBox.vue'
import ConfirmDialog     from '../components/ConfirmDialog.vue'
import StockSearchBox    from '../components/StockSearchBox.vue'
import WatchlistStats    from '../components/WatchlistStats.vue'
import WatchlistToolbar  from '../components/WatchlistToolbar.vue'
import WatchlistStockCard from '../components/WatchlistStockCard.vue'

const router = useRouter()
const route  = useRoute()

// ── List state ────────────────────────────────────────────────────────────────
const loading   = ref(false)
const listError = ref('')
const items     = ref([])

// ── Filter & sort state ───────────────────────────────────────────────────────
const filters = ref({
  market:       '',
  direction:    '',
  industry:     '',
  reportFilter: '',
})
const sortKey = ref('default')

// ── Bulk mode state ───────────────────────────────────────────────────────────
const bulkMode        = ref(false)
const selectedIds     = reactive(new Set())
const batchConfirmOpen = ref(false)
const batchDeleting   = ref(false)
const batchStatus     = ref('')

// ── Add form state ────────────────────────────────────────────────────────────
const adding   = ref(false)
const addError = ref('')
const addOpen = ref(false)
const addSearch = ref(null)
const addTrigger = ref(null)
const form = reactive({ market: 'CN', symbol: '', stock: null })
const validSymbol = computed(() => (form.market === 'CN' ? /^\d{6}$/ : /^\d{1,5}$/).test(form.symbol.trim()))

// ── Single delete state ───────────────────────────────────────────────────────
const confirmOpen        = ref(false)
const deleteLoading      = ref(false)
const pendingDeleteItem  = ref(null)

// ── Note editing state ────────────────────────────────────────────────────────
const editingNoteId = ref(null)
const editNoteValue = ref('')
const savingNoteId  = ref(null)
const noteError     = ref('')

// ── Computed: all industries from items ──────────────────────────────────────
const allIndustries = computed(() => {
  const names = items.value.map(i => i.industry_name).filter(Boolean)
  return [...new Set(names)].sort()
})

// ── Computed: filtered + sorted items ────────────────────────────────────────
const filteredItems = computed(() => {
  const f = filters.value
  let list = items.value.filter(item => {
    // Market
    if (f.market && item.market !== f.market) return false
    // Direction
    if (f.direction === 'up'     && !(item.change_pct != null && item.change_pct > 0 && item.quote_status !== 'failed')) return false
    if (f.direction === 'down'   && !(item.change_pct != null && item.change_pct < 0 && item.quote_status !== 'failed')) return false
    if (f.direction === 'unavail' && item.quote_status !== 'failed' && item.latest_price != null) return false
    // Industry
    if (f.industry) {
      const iname = item.industry_name || ''
      if (iname !== f.industry) return false
    }
    // Report filter
    if (f.reportFilter === 'has'  && !item.latest_report) return false
    if (f.reportFilter === 'none' &&  item.latest_report) return false
    return true
  })

  // Sort
  const key = sortKey.value
  if (key === 'default') return list

  return [...list].sort((a, b) => {
    if (key === 'change_desc') {
      const av = a.change_pct ?? -Infinity
      const bv = b.change_pct ?? -Infinity
      return bv - av
    }
    if (key === 'change_asc') {
      const av = a.change_pct ?? Infinity
      const bv = b.change_pct ?? Infinity
      return av - bv
    }
    if (key === 'symbol') {
      const as = `${a.market}/${a.symbol}`
      const bs = `${b.market}/${b.symbol}`
      return as < bs ? -1 : as > bs ? 1 : 0
    }
    if (key === 'name') {
      const an = (a.name || a.symbol).toLowerCase()
      const bn = (b.name || b.symbol).toLowerCase()
      return an < bn ? -1 : an > bn ? 1 : 0
    }
    return 0
  })
})

// ── Load (enriched with fallback) ─────────────────────────────────────────────
async function loadItems() {
  loading.value = true
  listError.value = ''
  try {
    const data = await getWatchlistEnriched()
    items.value    = data.items
  } catch {
    try {
      const data = await listWatchlist()
      items.value = data.items
    } catch (e) {
      listError.value = e.message || t('wl_load_fail')
    }
  } finally {
    loading.value = false
  }
}

// ── Add ───────────────────────────────────────────────────────────────────────
function onSearchSelect(item) {
  form.symbol = item.symbol
  form.stock = item
}

function clearAddStock() {
  form.symbol = ''
  form.stock = null
  addError.value = ''
}

async function openAdd() {
  addOpen.value = true
  await nextTick()
  addSearch.value?.focus()
}

function toggleAdd() {
  if (addOpen.value) addOpen.value = false
  else void openAdd()
}

async function handleAdd(event) {
  if (event?.isComposing || !validSymbol.value || adding.value) return
  const sym = form.market === 'HK' ? form.symbol.trim().padStart(5, '0') : form.symbol.trim()
  adding.value  = true
  addError.value = ''
  try {
    const body = { market: form.market, symbol: sym }
    if (form.stock?.symbol === sym && form.stock.name) body.name = form.stock.name
    await addWatchlist(body)
    form.symbol = ''
    form.stock = null
    addOpen.value = false
    await loadItems()
  } catch (e) {
    addError.value = e.status === 409 ? t('wl_add_dup') : (e.message || t('wl_add_fail'))
  } finally {
    adding.value = false
    if (!addOpen.value) {
      await nextTick()
      addTrigger.value?.focus()
    }
  }
}

// ── Single delete ─────────────────────────────────────────────────────────────
function handleDelete(item) {
  pendingDeleteItem.value = item
  confirmOpen.value = true
}

function cancelDelete() {
  pendingDeleteItem.value = null
  confirmOpen.value = false
}

async function doDelete() {
  const item = pendingDeleteItem.value
  if (!item) return
  deleteLoading.value = true
  try {
    await deleteWatchlist(item.id)
    confirmOpen.value       = false
    pendingDeleteItem.value = null
    await loadItems()
  } catch (e) {
    listError.value   = e.message || t('wl_del_fail')
    confirmOpen.value = false
  } finally {
    deleteLoading.value = false
  }
}

// ── Bulk mode ─────────────────────────────────────────────────────────────────
function toggleBulk() {
  bulkMode.value = !bulkMode.value
  if (!bulkMode.value) {
    selectedIds.clear()
    batchStatus.value = ''
  }
}

function toggleSelect(id) {
  if (selectedIds.has(id)) selectedIds.delete(id)
  else selectedIds.add(id)
}

function openBatchConfirm() {
  if (selectedIds.size === 0) return
  batchConfirmOpen.value = true
}

function handleCompare() {
  const count = selectedIds.size
  if (count < 2) return
  if (count > 4) return
  const selectedItems = items.value.filter(item => selectedIds.has(item.id))
  const stocksParam = selectedItems
    .map(item => `${item.market}:${item.symbol}`)
    .join(',')
  router.push({ path: '/compare', query: { stocks: stocksParam } })
}

async function doBatchDelete() {
  batchDeleting.value = true
  batchStatus.value   = ''
  const ids = [...selectedIds]
  try {
    const results = await Promise.allSettled(ids.map(id => deleteWatchlist(id)))
    const succeeded = results.filter(r => r.status === 'fulfilled').length
    const failed    = results.filter(r => r.status === 'rejected').length

    // Remove successfully deleted items locally
    const failedIds = new Set(
      results
        .map((r, i) => r.status === 'rejected' ? ids[i] : null)
        .filter(Boolean)
    )
    items.value = items.value.filter(item => !ids.includes(item.id) || failedIds.has(item.id))

    selectedIds.clear()
    batchConfirmOpen.value = false
    batchStatus.value = t('wl_batch_result', { success: succeeded, fail: failed })

    if (failed > 0) {
      // Full reload to sync state
      await loadItems()
    }
  } catch {
    batchStatus.value = t('wl_batch_fail')
  } finally {
    batchDeleting.value = false
    bulkMode.value      = false
  }
}

// ── Note editing (logic unchanged from original WatchlistView) ────────────────
async function startEditNote(item) {
  if (savingNoteId.value) return
  if (editingNoteId.value === item.id) return
  if (editingNoteId.value !== null) {
    const prev = items.value.find(i => i.id === editingNoteId.value)
    if (prev) {
      await saveNote(prev)
      if (noteError.value) return
    }
  }
  noteError.value     = ''
  editingNoteId.value = item.id
  editNoteValue.value = item.note ?? ''
}

async function saveNote(item) {
  if (savingNoteId.value === item.id) return
  const newNote = editNoteValue.value.trim()
  const oldNote = item.note ?? ''
  if (newNote === oldNote) {
    editingNoteId.value = null
    noteError.value     = ''
    return
  }
  savingNoteId.value = item.id
  noteError.value    = ''
  try {
    const updated = await patchWatchlist(item.id, { note: newNote })
    item.note           = updated.note
    editingNoteId.value = null
  } catch (e) {
    noteError.value = e.message || '保存失败'
    await nextTick()
    // focus is handled by WatchlistStockCard's watch on isEditingNote
  } finally {
    savingNoteId.value = null
  }
}

function cancelEditNote() {
  editingNoteId.value = null
  noteError.value     = ''
}

function resetFilters() {
  filters.value = { market: '', direction: '', industry: '', reportFilter: '' }
  sortKey.value = 'default'
}

// ── Navigation ────────────────────────────────────────────────────────────────
function goDetail(item) {
  router.push(`/stocks/${item.market}/${item.symbol}`)
}

function goAnalyze(item) {
  router.push({ path: '/research', query: { market: item.market, symbol: item.symbol } })
}

function goHistory(item) {
  router.push({ path: '/history', query: { market: item.market, symbol: item.symbol } })
}

onMounted(async () => {
  await loadItems()
  // Auto-enter bulk mode when navigating from HomeDashboardPanel "批量对比" button
  if (route.query.mode === 'compare') {
    bulkMode.value = true
  }
})
</script>

<style scoped>
:global(html[data-theme="light-holo"] body:has(.watchlist-shell)) { background: #f4f8ff; }
.watchlist-shell { max-width: 1140px; }
.watchlist-page { display: grid; gap: 16px; }
.wv-hero {
  position: relative;
  isolation: isolate;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 18px;
  min-height: 168px;
  padding: 26px 30px;
  overflow: hidden;
  border: 1px solid var(--border);
  border-radius: 22px;
  background: linear-gradient(112deg, var(--surface) 42%, color-mix(in srgb, #4689ff 10%, var(--surface)));
}
.wv-flow {
  position: absolute;
  inset: 0 0 0 auto;
  width: min(44%, 360px);
  height: 100%;
  z-index: -1;
  mask-image: linear-gradient(to right, transparent, #000 38%);
}
.wv-hero-copy { min-width: 0; }
.wv-kicker {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 4px 10px;
  border-radius: 999px;
  background: color-mix(in srgb, #11a8bd 12%, var(--surface));
  color: var(--text);
  font-size: 11px;
  font-weight: 650;
}
.wv-kicker i { width: 6px; height: 6px; border-radius: 50%; background: #0896a8; }
.wv-title { font-size: clamp(29px, 4vw, 40px); font-weight: 730; line-height: 1.15; margin: 9px 0 6px; }
.wv-subtitle { color: var(--muted); font-size: 14px; }
.wv-primary {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 44px;
  padding: 0 17px;
  border: 1px solid transparent;
  border-radius: 999px;
  background: #1258da;
  color: #fff;
  font: inherit;
  font-weight: 650;
  cursor: pointer;
  transition: background-color .18s;
}
.wv-primary:hover:not(:disabled) { background: #0b47bc; }
.wv-primary:disabled { opacity: .55; cursor: not-allowed; }
.wv-primary:focus-visible, .wv-link-btn:focus-visible { outline: 2px solid var(--accent); outline-offset: 3px; }
.wv-add-panel, .wv-list-panel { min-width: 0; border: 1px solid var(--border); border-radius: 18px; background: var(--surface); }
.wv-add-panel { padding: 15px 18px; }
.wv-add-row { display: flex; align-items: center; gap: 10px; }
.wv-add-row > :nth-child(2) { min-width: 0; flex: 1; }
.wv-add-row > select { max-width: 38%; min-height: 44px; }
.wv-add-row :deep(.ssb-input) { min-height: 44px; border-radius: 12px; }
.wv-list-heading { display: flex; align-items: center; gap: 10px; padding: 17px 20px 4px; }
.wv-list-heading h2 { font-size: 17px; line-height: 1.4; }
.wv-count { padding: 2px 8px; border-radius: 999px; background: var(--surface2); color: var(--muted); font-size: 12px; font-variant-numeric: tabular-nums; }
.wv-rows { display: grid; padding: 0 8px 8px; }
.wv-empty { padding: 36px 16px; text-align: center; color: var(--muted); }
.wv-message, .wv-batch-status { margin: 8px 18px; padding: 10px 12px; border-radius: 10px; background: var(--surface2); }
.wv-message { color: var(--danger); }
.wv-link-btn { border: 0; background: transparent; color: var(--accent); cursor: pointer; font: inherit; min-height: 36px; padding-inline: 5px; }

@media (min-width: 1024px) {
  .watchlist-shell { max-width: min(1140px, calc(100% - 240px)); }
}
@media (max-width: 540px) {
  .watchlist-page { gap: 12px; }
  .wv-hero { align-items: flex-start; flex-direction: column; gap: 14px; padding: 18px; border-radius: 18px; }
  .wv-flow { width: 64%; opacity: .7; }
  .wv-subtitle { font-size: 13px; }
  .wv-list-heading { padding-inline: 14px; }
  .wv-add-panel { padding: 12px; }
  .wv-rows { padding-inline: 5px; }
}
</style>
