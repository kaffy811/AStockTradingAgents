<template>
  <section class="quick-actions" :aria-busy="loading" aria-labelledby="qa-heading">
    <div class="qa-header">
      <div><h2 id="qa-heading">{{ t('chat_recommend_title') }}</h2><p>{{ t('chat_recommend_hint') }}</p></div>
      <button type="button" class="qa-shuffle" :disabled="loading" @click="loadSuggestions" :title="t('chat_qa_shuffle')">
        <svg :class="{ spinning: loading }" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="M20 7v5h-5M4 17v-5h5M5.3 8a7 7 0 0 1 11.5-2L20 9M4 15l3.2 3A7 7 0 0 0 18.7 16" /></svg>
        {{ t('chat_qa_shuffle') }}
      </button>
    </div>
    <div v-if="loading && !currentSet.length" class="qa-skeleton-grid" aria-hidden="true">
      <div v-for="index in 2" :key="index" class="qa-skeleton"><i /><i /><i /></div>
    </div>
    <p v-if="loading && !currentSet.length" class="qa-status" role="status">{{ t('chat_suggestions_loading') }}</p>
    <p v-else-if="failed" class="qa-status qa-status--error" role="status">{{ t(currentSet.length ? 'chat_recommend_refresh_failed' : 'chat_suggestions_failed') }}</p>
    <p v-else-if="!currentSet.length" class="qa-status" role="status">{{ t('chat_suggestions_empty') }}</p>

    <div v-if="currentSet.length" class="qa-card-grid">
      <button v-for="q in researchItems" :key="q.id" type="button" class="qa-card qa-chip" :class="'qa-card--' + q.kind" :aria-label="q.prompt" @click="$emit('fill', q.prompt)">
        <span class="qa-card-top">
          <span class="qa-kind"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path :d="kindPath(q.kind)" /></svg>{{ t(q.kind === 'watchlist' ? 'chat_recommend_watchlist' : q.kind === 'announcement' ? 'chat_recommend_announcement' : 'chat_recommend_title') }}</span>
          <time v-if="sourceDate(q)" :datetime="sourceDate(q)">{{ sourceDate(q) }}</time>
        </span>
        <span class="qa-question">{{ questionTitle(q) }}</span>
        <span class="qa-basis">{{ q.kind === 'watchlist' ? t('chat_recommend_quote_hint') : q.basis }}</span>
        <span class="qa-card-bottom" aria-hidden="true"><span>{{ q.symbol || '' }}</span><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M5 12h14m-5-5 5 5-5 5" /></svg></span>
      </button>
      <div v-if="learningItems.length" class="qa-learning" :class="{ 'qa-learning--wide': !researchItems.length }">
        <div class="qa-learning-heading">
          <span class="qa-learning-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M12 6c-3-2-6-2-9-1v14c3-1 6-1 9 1 3-2 6-2 9-1V5c-3-1-6-1-9 1Zm0 0v14" /></svg></span>
          <div><h3>{{ t('chat_recommend_learning') }}</h3><p>{{ learningItems[0].basis || t('chat_recommend_learning_sub') }}</p></div>
        </div>
        <div class="qa-learning-chips"><button v-for="q in learningItems" :key="q.id" type="button" class="qa-learning-chip qa-chip" @click="$emit('fill', q.prompt)">{{ q.prompt }}</button></div>
      </div>
    </div>
  </section>
</template>

<script setup>
import { REPORT_QA_UI_ENABLED } from '../../utils/researchCapabilities.js'
import { computed, ref, watch, onMounted, onBeforeUnmount } from 'vue'
import { useI18n } from '../../utils/i18n.js'
import { getChatSuggestions } from '../../api/chat.js'

defineEmits(['fill'])
const { t, locale } = useI18n()
const currentSet = ref([])
const loading = ref(false)
const failed = ref(false)
const researchItems = computed(() => currentSet.value.filter(item => item.kind !== 'education'))
const learningItems = computed(() => currentSet.value.filter(item => item.kind === 'education'))
let offset = 0
let request

function eligibleItems(items) {
  const seen = new Set()
  const ids = new Set()
  return (Array.isArray(items) ? items : []).filter(item => {
    if (!item || typeof item.id !== 'string' || !item.id.trim() || typeof item.prompt !== 'string' || !item.prompt.trim()) return false
    if (!['announcement', 'watchlist', 'education', 'report'].includes(item.kind)) return false
    if (!REPORT_QA_UI_ENABLED && item.kind === 'report') return false
    const key = item.prompt.trim().toLocaleLowerCase()
    if (seen.has(key) || ids.has(item.id)) return false
    seen.add(key)
    ids.add(item.id)
    return true
  }).slice(0, 4)
}
function kindPath(kind) {
  return kind === 'watchlist' ? 'M4 5v14h16M7 14l4-5 4 3 5-7' : 'M6 3h9l4 4v14H6zM14 3v5h5M9 12h7M9 16h5'
}
function sourceDate(item) {
  if (typeof item.as_of !== 'string' || !/^\d{4}-\d{2}-\d{2}(?:T|$)/.test(item.as_of)) return ''
  const date = item.as_of.slice(0, 10)
  const parsed = new Date(date + 'T00:00:00Z')
  return !Number.isNaN(parsed.valueOf()) && parsed.toISOString().slice(0, 10) === date ? date : ''
}
function questionTitle(item) {
  // Only shorten the visual label. Filling preserves the server's full question.
  const short = item.kind === 'announcement' ? item.prompt.split('重点看《')[0].split(' Include ')[0].trim() : item.prompt
  return short || item.prompt
}
async function loadSuggestions() {
  request?.abort()
  const controller = new AbortController()
  request = controller
  loading.value = true
  failed.value = false
  const timeout = setTimeout(() => controller.abort(), 10000)
  try {
    const result = await getChatSuggestions(locale.value, offset, controller.signal)
    if (request !== controller) return
    currentSet.value = eligibleItems(result.items)
    offset = Number.isSafeInteger(result.next_offset) && result.next_offset >= 0 ? result.next_offset : 0
  } catch {
    if (request === controller) failed.value = true
  } finally {
    clearTimeout(timeout)
    if (request === controller) { request = null; loading.value = false }
  }
}
function refreshVisible() {
  if (document.visibilityState === 'visible') void loadSuggestions()
}
watch(locale, () => { offset = 0; currentSet.value = []; void loadSuggestions() })
onMounted(() => { void loadSuggestions(); document.addEventListener('visibilitychange', refreshVisible) })
onBeforeUnmount(() => {
  request?.abort()
  request = null
  document.removeEventListener('visibilitychange', refreshVisible)
})
</script>

<style scoped>
.quick-actions { width: 100%; }
.qa-header { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-bottom: 16px; }
.qa-header h2 { margin: 0; color: var(--text); font-size: 15px; font-weight: 650; }
.qa-header p { margin: 5px 0 0; color: var(--muted); font-size: 12px; line-height: 1.5; }
.qa-shuffle { display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0; gap: 7px; min-height: 40px; padding: 0 12px; border: 1px solid var(--border-soft); border-radius: 10px; background: var(--surface-card, #fff); color: var(--text-secondary); font-size: 12px; font-weight: 550; cursor: pointer; }
.qa-shuffle svg { width: 15px; height: 15px; }
.qa-shuffle:hover:not(:disabled) { color: var(--accent); border-color: var(--accent); }
.qa-shuffle:disabled { opacity: .55; cursor: wait; }
.qa-card-grid, .qa-skeleton-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.qa-card { display: flex; flex-direction: column; align-items: stretch; min-width: 0; min-height: 180px; padding: 20px; border: 1px solid var(--border-soft, #e3eaf4); border-radius: 17px; background: var(--surface-card, #fff); text-align: left; color: var(--text); cursor: pointer; transition: border-color .18s, box-shadow .18s, transform .18s; }
.qa-card:hover { border-color: var(--accent); box-shadow: 0 6px 20px rgb(35 83 170 / 6%); transform: translateY(-1px); }
.qa-card-top { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; }
.qa-kind { display: inline-flex; align-items: center; gap: 6px; color: var(--accent, #2459dd); font-size: 11px; font-weight: 650; }
.qa-kind svg { width: 16px; height: 16px; }
.qa-card time { color: var(--muted); font-size: 11px; font-variant-numeric: tabular-nums; }
.qa-question { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden; margin-top: 14px; font-size: 17px; line-height: 1.55; font-weight: 620; overflow-wrap: anywhere; }
.qa-basis { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden; margin-top: 8px; color: var(--muted); font-size: 12px; line-height: 1.65; overflow-wrap: anywhere; }
.qa-card-bottom { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-top: auto; padding-top: 16px; color: var(--muted); font-size: 11px; font-variant-numeric: tabular-nums; }
.qa-card-bottom svg { width: 18px; height: 18px; color: var(--accent); }
.qa-learning { min-width: 0; padding: 20px; border: 1px solid var(--border-soft, #e3eaf4); border-radius: 17px; background: var(--surface-muted, #f1f5fb); }
.qa-learning--wide { grid-column: 1 / -1; }
.qa-learning-heading { display: flex; align-items: flex-start; gap: 10px; }
.qa-learning-icon { display: grid; place-items: center; flex-shrink: 0; width: 32px; height: 32px; border-radius: 10px; background: var(--surface-card, #fff); color: var(--text-secondary); }
.qa-learning-icon svg { width: 18px; height: 18px; }
.qa-learning h3 { margin: 0; font-size: 14px; font-weight: 650; color: var(--text); }
.qa-learning-heading p { margin: 5px 0 0; color: var(--muted); font-size: 11px; line-height: 1.6; }
.qa-learning-chips { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 18px; }
.qa-learning-chip { min-height: 38px; max-width: 100%; padding: 8px 11px; border: 1px solid var(--border-soft); border-radius: 9px; background: var(--surface-card, #fff); color: var(--text-secondary); font-size: 12px; line-height: 1.5; text-align: left; overflow-wrap: anywhere; cursor: pointer; transition: color .15s, border-color .15s; }
.qa-learning-chip:hover { color: var(--accent); border-color: var(--accent); }
.qa-card:focus-visible, .qa-learning-chip:focus-visible, .qa-shuffle:focus-visible { outline: 2px solid var(--accent, #2459dd); outline-offset: 3px; }
.qa-status { margin: 10px 0 16px; color: var(--muted); font-size: 13px; line-height: 1.7; }
.qa-status--error { color: var(--warn, #956222); }
.qa-skeleton { min-height: 180px; padding: 20px; border: 1px solid var(--border-soft); border-radius: 17px; background: var(--surface-card, #fff); }
.qa-skeleton i { display: block; height: 12px; margin: 8px 0 22px; border-radius: 5px; background: var(--border-soft); }
.qa-skeleton i:first-child { width: 30%; }.qa-skeleton i:last-child { width: 65%; }
.spinning { animation: qa-rotate 1s linear infinite; }
@keyframes qa-rotate { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .qa-card, .qa-learning-chip, .qa-shuffle { transition: none; }.spinning { animation: none; } }
@media (max-width: 640px) {
  .qa-header { align-items: flex-start; gap: 8px; margin-bottom: 12px; }
  .qa-header p { max-width: 185px; font-size: 11px; }
  .qa-shuffle { min-height: 44px; padding: 0 11px; }
  .qa-card-grid, .qa-skeleton-grid { grid-template-columns: minmax(0, 1fr); gap: 10px; }
  .qa-card { padding: 17px; min-height: 150px; border-radius: 15px; }
  .qa-question { font-size: 16px; margin-top: 11px; }
  .qa-learning { padding: 17px; border-radius: 15px; }
  .qa-learning-chip { min-height: 44px; }
}
</style>
