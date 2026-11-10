<template>
  <div class="chat-evidence">
    <button
      type="button"
      class="chat-evidence-toggle"
      :aria-expanded="expanded"
      :aria-controls="panelId"
      @click="toggle"
    >{{ t(expanded ? 'chat_evidence_hide' : 'chat_evidence_show') }}</button>

    <div v-show="expanded" :id="panelId" class="chat-evidence-panel">
      <p v-if="state === 'loading'" role="status">{{ t('chat_evidence_loading') }}</p>
      <p v-else-if="state === 'unavailable'" role="status">{{ t('chat_evidence_unavailable') }}</p>
      <template v-else-if="state === 'error'">
        <p role="alert">{{ t('chat_evidence_error') }}</p>
        <button type="button" class="chat-evidence-toggle" @click="load">{{ t('chat_retry') }}</button>
      </template>
      <table v-else-if="state === 'ready'" :aria-label="t('chat_evidence_show')">
        <thead>
          <tr>
            <th scope="col">{{ t('chat_evidence_metric') }}</th>
            <th scope="col">{{ t('chat_evidence_value') }}</th>
            <th scope="col">{{ t('chat_evidence_unit') }}</th>
            <th scope="col">{{ t('chat_evidence_date') }}</th>
            <th scope="col">{{ t('chat_evidence_source') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(fact, index) in facts" :key="index">
            <th scope="row" v-text="metricLabel(fact.metric)"></th>
            <td v-text="fact.display_value ?? fact.canonical_value ?? fact.value ?? '—'"></td>
            <td v-text="(fact.display_value != null ? fact.display_unit ?? fact.unit : fact.unit) || '—'"></td>
            <td v-text="fact.report_period || fact.period_end || fact.as_of || fact.period || fact.available_at || '—'"></td>
            <td v-text="sourceLabel(fact)"></td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, shallowRef } from 'vue'
import { getChatMessageEvidence } from '../../api/chat.js'
import { useI18n } from '../../utils/i18n.js'

const props = defineProps({
  sessionId: { type: String, required: true },
  messageId: { type: String, required: true },
})

const { t } = useI18n()
const panelId = computed(() => `chat-evidence-${props.messageId}`)
const expanded = ref(false)
const state = ref('idle')
const facts = shallowRef([])
let pending = null

function metricLabel(metric) {
  const key = `chat_evidence_metric_${metric}`
  const label = t(key)
  return label === key ? metric : label
}

function sourceLabel(fact) {
  if (!Array.isArray(fact.evidence) || !fact.evidence.length) {
    return fact.source || fact.provider || '—'
  }
  const references = fact.evidence.filter(row => row?.report_id != null).map(row =>
    row.page_start == null
      ? t('chat_evidence_report', { id: row.report_id })
      : t('chat_evidence_report_page', { id: row.report_id, page: row.page_start }),
  )
  return [...new Set(references)].join(' / ') || t('chat_evidence_official_report')
}

function toggle() {
  expanded.value = !expanded.value
  if (expanded.value && state.value === 'idle') void load()
}

async function load() {
  if (pending || state.value === 'ready') return
  const controller = new AbortController()
  pending = controller
  state.value = 'loading'
  const timeout = setTimeout(() => controller.abort(), 10000)
  try {
    const result = await getChatMessageEvidence(props.sessionId, props.messageId, controller.signal)
    if (pending !== controller) return
    if (result?.message_id !== props.messageId || !Array.isArray(result.payload?.facts)) {
      state.value = 'error'
      return
    }
    facts.value = result.payload.facts.filter(fact => typeof fact?.metric === 'string' && fact.metric)
    state.value = facts.value.length ? 'ready' : 'unavailable'
  } catch (error) {
    if (pending === controller) state.value = error?.status === 404 ? 'unavailable' : 'error'
  } finally {
    clearTimeout(timeout)
    if (pending === controller) pending = null
  }
}

onBeforeUnmount(() => {
  const controller = pending
  pending = null
  controller?.abort()
})
</script>

<style scoped>
.chat-evidence { margin-top: 10px; }
.chat-evidence-toggle {
  border: 1px solid var(--border-soft);
  border-radius: 6px;
  padding: 4px 9px;
  background: var(--surface2);
  color: var(--text);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}
.chat-evidence-panel {
  overflow-x: auto;
  margin-top: 6px;
  font-size: 12px;
}
.chat-evidence-panel p { margin: 4px 0; color: var(--muted); }
.chat-evidence-panel table { width: 100%; border-collapse: collapse; }
.chat-evidence-panel th,
.chat-evidence-panel td {
  padding: 5px 8px;
  border-bottom: 1px solid var(--border-soft);
  text-align: start;
}
.chat-evidence-panel thead,
.chat-evidence-panel td:nth-child(2) { white-space: nowrap; }
.chat-evidence-panel tbody th { font-weight: 500; }
</style>
