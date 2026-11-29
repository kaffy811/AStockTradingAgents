<template>
  <div class="quick-actions">
    <div class="qa-header">
      <span class="qa-label">{{ t('chat_quick_start') }}</span>
      <button class="qa-shuffle" :disabled="loading" @click="loadSuggestions" :title="t('chat_qa_shuffle')">
        <span>↻</span> {{ t('chat_qa_shuffle') }}
      </button>
    </div>
    <p v-if="loading && !currentSet.length" role="status">{{ t('chat_suggestions_loading') }}</p>
    <p v-else-if="failed" role="status">{{ t('chat_suggestions_failed') }}</p>
    <p v-else-if="!currentSet.length" role="status">{{ t('chat_suggestions_empty') }}</p>
    <div class="qa-chips">
      <button
        v-for="q in currentSet"
        :key="q.id"
        class="qa-chip"
        @click="$emit('fill', q.prompt)"
      >
        <span class="qa-chip-icon" aria-hidden="true">{{ { announcement: '📰', report: '📋', watchlist: '☆' }[q.kind] }}</span>
        <span class="qa-chip-content"><span class="qa-chip-text">{{ q.prompt }}</span><small>{{ q.basis }}<template v-if="q.as_of"> · {{ q.as_of }}</template></small></span>
      </button>
    </div>
  </div>
</template>

<script setup>
import { ref, watch, onMounted, onBeforeUnmount } from 'vue'
import { useI18n } from '../../utils/i18n.js'
import { getChatSuggestions } from '../../api/chat.js'

defineEmits(['fill'])

const { t, locale } = useI18n()
const currentSet = ref([])
const loading = ref(false)
const failed = ref(false)
let offset = 0
let request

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
    currentSet.value = Array.isArray(result.items) ? result.items : []
    offset = result.next_offset || 0
  } catch {
    if (request === controller) { failed.value = true; currentSet.value = [] }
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
.quick-actions {
  width: 100%;
  max-width: 640px;
}

.qa-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}

.qa-label {
  font-size: 11px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--muted);
}

.qa-shuffle {
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  font-weight: 600;
  color: var(--muted);
  background: none;
  border: 1px solid var(--border-soft);
  border-radius: 12px;
  padding: 3px 8px;
  cursor: pointer;
  transition: color 0.15s, border-color 0.15s;
}

.qa-shuffle:hover {
  color: var(--accent);
  border-color: var(--accent);
}

.qa-chips {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.qa-chip {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  text-align: left;
  font-size: 13px;
  color: var(--text-secondary);
  background: var(--surface-card, var(--surface));
  border: 1px solid var(--border-soft);
  border-radius: 10px;
  padding: 9px 14px;
  cursor: pointer;
  transition: background 0.15s, color 0.15s, border-color 0.15s;
  -webkit-tap-highlight-color: transparent;
}

.qa-chip:hover {
  background: var(--status-info-bg);
  border-color: var(--accent);
  color: var(--accent);
}

.qa-chip:active { transform: scale(0.99); }

.qa-chip-icon {
  font-size: 15px;
  flex-shrink: 0;
}

.qa-chip-text {
  flex: 1;
  line-height: 1.3;
  overflow-wrap: anywhere;
}
.qa-chip-content { display: flex; flex-direction: column; gap: 5px; min-width: 0; }
.qa-chip-content small { color: var(--muted); font-size: 11px; line-height: 1.5; overflow-wrap: anywhere; }
.quick-actions > p { color: var(--muted); font-size: 13px; }

@media (max-width: 640px) {
  .qa-chip { font-size: 12px; padding: 8px 12px; }
  .qa-chip-icon { font-size: 14px; }
}
</style>
