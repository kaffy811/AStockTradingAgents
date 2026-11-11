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
      <template v-else-if="state === 'ready' && publication">
        <p>{{ t(publication.kind === 'company_news' ? 'chat_evidence_disclosures' : 'chat_evidence_ranking') }} · {{ publication.records.length }}</p>
        <div v-if="publication.kind === 'industry_hot_stocks' && publication.scope?.ranking_kind === 'close'">
          <p>{{ t('chat_evidence_close_ranking') }} · {{ publication.scope.trade_date }}</p>
          <p>{{ t('chat_evidence_coverage') }} {{ publication.scope.eligible_count }}/{{ publication.scope.constituent_count }} ({{ publication.scope.coverage_pct }}%)</p>
          <p>{{ t('chat_evidence_constituent_version') }} <code class="chat-evidence-version">{{ publication.scope.constituent_version }}</code></p>
        </div>
        <table :aria-label="t('chat_evidence_show')">
          <thead>
            <tr v-if="publication.kind === 'company_news'">
              <th scope="col">{{ t('chat_evidence_title') }}</th>
              <th scope="col">{{ t('chat_evidence_date') }}</th>
              <th scope="col">{{ t('chat_evidence_available_at') }}</th>
              <th scope="col">{{ t('chat_evidence_report_document') }}</th>
            </tr>
            <tr v-else>
              <th scope="col">{{ t('chat_evidence_rank') }}</th>
              <th scope="col">{{ t('chat_evidence_security') }}</th>
              <th scope="col">{{ t('chat_evidence_score') }}</th>
              <th scope="col">{{ t('chat_evidence_date') }}</th>
            </tr>
          </thead>
          <tbody v-if="publication.kind === 'company_news'">
            <tr v-for="record in publication.records" :key="record.evidence_id">
              <th scope="row" v-text="record.title"></th>
              <td>{{ record.published_at }}<span v-if="record.time_precision === 'date'"> · {{ t('chat_evidence_date_precision') }}</span></td>
              <td v-text="record.available_at"></td>
              <td>
                <a v-if="officialLink(record.source_url)" :href="officialLink(record.source_url)" target="_blank" rel="noopener noreferrer">{{ t('chat_evidence_report_document') }}</a>
                <span v-else>—</span>
              </td>
            </tr>
          </tbody>
          <tbody v-else>
            <tr v-for="record in publication.records" :key="record.evidence_id">
              <th scope="row" v-text="record.rank"></th>
              <td>{{ record.name }}（{{ record.symbol }}）</td>
              <td v-text="Number(record.score).toFixed(4)"></td>
              <td v-text="record.trade_date"></td>
            </tr>
          </tbody>
        </table>
      </template>
      <p v-if="state === 'ready' && marketOnly">{{ t('chat_evidence_market_only') }}</p>
      <table v-if="state === 'ready' && !publication" :aria-label="t('chat_evidence_show')">
        <thead>
          <tr>
            <th scope="col">{{ t('chat_evidence_metric') }}</th>
            <th scope="col">{{ t('chat_evidence_value') }}</th>
            <th scope="col">{{ t('chat_evidence_unit') }}</th>
            <th scope="col">{{ t('chat_evidence_date') }}</th>
            <th scope="col">{{ t('chat_evidence_report_document') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(fact, index) in facts" :key="index">
            <th scope="row" v-text="metricLabel(fact.metric)"></th>
            <td v-text="fact.display_value ?? fact.canonical_value ?? fact.value ?? '—'"></td>
            <td v-text="(fact.display_value != null ? fact.display_unit ?? fact.unit : fact.unit) || '—'"></td>
            <td v-text="fact.report_period || fact.period_end || fact.as_of || fact.period || fact.available_at || '—'"></td>
            <td>
              <ul v-if="fact.evidence?.some(row => evidenceLink(fact, row))" class="chat-evidence-report-links">
                <li v-for="row in fact.evidence" :key="row.evidence_id">
                  <a v-if="evidenceLink(fact, row)" :href="evidenceLink(fact, row)" target="_blank" rel="noopener noreferrer">
                    {{ t('chat_evidence_report_page', { id: row.report_id, page: row.page_start }) }}
                  </a>
                  <span v-else>{{ t('chat_evidence_unavailable') }}</span>
                </li>
              </ul>
              <span v-else>{{ reportReference(fact) }}</span>
            </td>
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
import { reportEvidenceLink } from '../../utils/publicResearchText.js'

const props = defineProps({
  sessionId: { type: String, required: true },
  messageId: { type: String, required: true },
})

const { t } = useI18n()
const panelId = computed(() => `chat-evidence-${props.messageId}`)
const expanded = ref(false)
const state = ref('idle')
const facts = shallowRef([])
const publication = shallowRef(null)
const marketOnly = computed(() => facts.value.length > 0 &&
  facts.value.every(fact => ['price', 'change_pct', 'period_change_pct'].includes(fact.metric)))
let pending = null

function officialLink(raw) {
  if (typeof raw !== 'string') return null
  try {
    const url = new URL(raw)
    if (url.protocol === 'https:' && !url.port && !url.username && !url.password &&
        ['cninfo.com.cn', 'www.cninfo.com.cn', 'static.cninfo.com.cn'].includes(url.hostname)) return url.href
  } catch { /* Invalid source links are rendered as plain text. */ }
  return null
}

function metricLabel(metric) {
  const key = `chat_evidence_metric_${metric}`
  const label = t(key)
  return label === key ? metric : label
}

function reportReference(fact) {
  if (!Array.isArray(fact.evidence) || !fact.evidence.length) {
    return '—'
  }
  const references = fact.evidence.filter(row => row?.report_id != null).map(row =>
    row.page_start == null
      ? t('chat_evidence_report', { id: row.report_id })
      : t('chat_evidence_report_page', { id: row.report_id, page: row.page_start }),
  )
  return [...new Set(references)].join(' / ') || t('chat_evidence_official_report')
}

function evidenceLink(fact, row) {
  return reportEvidenceLink(row, fact.ts_code)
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
    if (result?.message_id !== props.messageId) {
      state.value = 'error'
      return
    }
    const payload = result.payload
    if (payload?.version === 2 && ['company_news', 'industry_hot_stocks'].includes(payload.kind) &&
        Array.isArray(payload.records) && payload.records.length === payload.source_count &&
        payload.records.every(record => typeof record?.evidence_id === 'string')) {
      publication.value = payload
      state.value = payload.records.length ? 'ready' : 'unavailable'
      return
    }
    if (!Array.isArray(payload?.facts)) {
      state.value = 'error'
      return
    }
    facts.value = payload.facts.filter(fact => typeof fact?.metric === 'string' && fact.metric)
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
.chat-evidence-version { overflow-wrap: anywhere; }
.chat-evidence-report-links { list-style: none; margin: 0; padding: 0; }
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
