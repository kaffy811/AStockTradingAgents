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
      <template v-if="state === 'ready' && marketRecords.length">
        <h4>{{ t('chat_evidence_market_snapshot') }}</h4>
        <p>{{ t('chat_evidence_market_time_note') }}</p>
        <table :aria-label="t('chat_evidence_market_snapshot')">
          <thead><tr><th>{{ t('chat_evidence_security') }}</th><th>{{ t('chat_evidence_metric') }}</th><th>{{ t('chat_evidence_value') }}</th><th>{{ t('chat_evidence_unit') }}</th><th>{{ t('chat_evidence_date') }}</th><th>{{ t('chat_evidence_quality') }}</th></tr></thead>
          <tbody><tr v-for="row in marketRecords" :key="row.evidence_id">
            <td>{{ row.entity_id }}</td><th scope="row">{{ metricLabel(row.field) }}</th><td>{{ row.value }}</td><td>{{ row.unit }}</td>
            <td>{{ row.observed_at }}</td><td>{{ t(`chat_evidence_quality_${row.quality_status}`) }}</td>
          </tr></tbody>
        </table>
        <p v-if="marketRecords.some(row => row.formula)">{{ t('chat_evidence_interval_formula') }}</p>
        <p v-if="marketRecords.some(row => row.price_basis !== 'not_applicable' && !row.adjustment_version)">{{ t('chat_evidence_adjustment_unverified') }}</p>
      </template>
      <p v-if="state === 'loading'" role="status">{{ t('chat_evidence_loading') }}</p>
      <p v-else-if="state === 'unavailable'" role="status">{{ t('chat_evidence_unavailable') }}</p>
      <template v-else-if="state === 'error'">
        <p role="alert">{{ t('chat_evidence_error') }}</p>
        <button type="button" class="chat-evidence-toggle" @click="load">{{ t('chat_retry') }}</button>
      </template>
      <template v-else-if="state === 'ready' && policies">
        <p>{{ t('chat_evidence_policy') }} · {{ policies.records.length }}</p>
        <article v-for="record in policies.records" :key="record.chunk_id" class="chat-evidence-policy">
          <strong>{{ record.heading }} · {{ t('chat_evidence_policy_version') }} {{ record.revision }}</strong>
          <p>{{ record.institution }} / {{ record.market }} / {{ record.product }} / {{ record.audience }}</p>
          <blockquote v-text="record.evidence_text"></blockquote>
          <p>{{ t('chat_evidence_policy_effective') }} {{ record.effective_from }}</p>
          <a v-if="policyLink(record.source_url)" :href="policyLink(record.source_url)" target="_blank" rel="noopener noreferrer">{{ t('chat_evidence_report_document') }}</a>
        </article>
      </template>
      <template v-else-if="state === 'ready' && publication">
        <p>{{ t(publicationTitle) }} · {{ publication.records.length }}</p>
        <div v-if="publication.kind === 'industry_hot_stocks' && publication.scope?.ranking_kind === 'close'">
          <p>{{ t('chat_evidence_close_ranking') }} · {{ publication.scope.trade_date }}</p>
          <p>{{ t('chat_evidence_coverage') }} {{ publication.scope.eligible_count }}/{{ publication.scope.constituent_count }} ({{ publication.scope.coverage_pct }}%)</p>
          <p>{{ t('chat_evidence_constituent_version') }} <code class="chat-evidence-version">{{ publication.scope.constituent_version }}</code></p>
        </div>
        <table :aria-label="t('chat_evidence_show')">
          <thead>
            <tr v-if="publication.kind === 'industry_market'">
              <th>{{ t('chat_evidence_industry') }}</th><th>{{ t('chat_evidence_sample_return') }}</th>
              <th>{{ t('chat_evidence_sample_amount') }}</th><th>{{ t('chat_evidence_sample_breadth') }}</th>
              <th>{{ t('chat_evidence_coverage') }}</th><th>{{ t('chat_evidence_date') }}</th>
            </tr>
            <tr v-else-if="['company_news', 'market_news'].includes(publication.kind)">
              <th scope="col">{{ t('chat_evidence_title') }}</th>
              <th scope="col">{{ t('chat_evidence_source') }}</th>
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
          <tbody v-if="publication.kind === 'industry_market'">
            <tr v-for="record in publication.records" :key="record.evidence_id">
              <th>{{ record.name }}</th><td>{{ Number(record.avg_change_pct).toFixed(2) }}%</td>
              <td>{{ (record.amount_cny / 1e8).toFixed(2) }}</td><td>{{ record.up_count }}/{{ record.sample_count }}</td>
              <td>{{ record.coverage_pct }}%</td><td>{{ record.trade_date }}</td>
            </tr>
          </tbody>
          <tbody v-else-if="['company_news', 'market_news'].includes(publication.kind)">
            <tr v-for="record in publication.records" :key="record.evidence_id">
              <th scope="row" v-text="record.title"></th>
              <td>{{ record.source_type === 'media_report' ? t(record.relevance === 'company_mentioned' ? 'chat_evidence_media_mention' : 'chat_evidence_media_report') : t('chat_evidence_disclosures') }}</td>
              <td>{{ record.published_at }}<span v-if="record.time_precision === 'date'"> · {{ t('chat_evidence_date_precision') }}</span></td>
              <td>{{ record.available_at || '—' }}</td>
              <td>
                <a v-if="sourceLink(record)" :href="sourceLink(record)" target="_blank" rel="noopener noreferrer">{{ t('chat_evidence_report_document') }}</a>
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
      <table v-if="state === 'ready' && facts.length && !publication && !policies" :aria-label="t('chat_evidence_show')">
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
const policies = shallowRef(null)
const marketRecords = shallowRef([])
const publicationTitle = computed(() => publication.value?.kind === 'market_news' ? 'chat_evidence_news_sources' : publication.value?.kind === 'industry_market' ? 'chat_evidence_industry_market' : publication.value?.kind !== 'company_news'
  ? 'chat_evidence_ranking' : publication.value.records.some(row => row.source_type === 'media_report')
    ? 'chat_evidence_news_sources' : 'chat_evidence_disclosures')
const marketOnly = computed(() => facts.value.length > 0 &&
  facts.value.every(fact => ['price', 'change_pct', 'period_change_pct'].includes(fact.metric)))
let pending = null

function policyLink(raw) {
  if (typeof raw !== 'string' || raw.length > 1000 || /[\s<>()[\]\\\x00-\x1f\x7f]/.test(raw)) return null
  try {
    const url = new URL(raw)
    return url.protocol === 'https:' && !url.username && !url.password && !url.port && url.pathname !== '/' ? url.href : null
  } catch { return null }
}

function officialLink(raw) {
  if (typeof raw !== 'string') return null
  try {
    const url = new URL(raw)
    if (url.protocol === 'https:' && !url.port && !url.username && !url.password &&
        ['cninfo.com.cn', 'www.cninfo.com.cn', 'static.cninfo.com.cn'].includes(url.hostname)) return url.href
  } catch { /* Invalid source links are rendered as plain text. */ }
  return null
}

function sourceLink(record) {
  if (record.source_type !== 'media_report') return officialLink(record.source_url)
  const raw = record.source_url
  if (typeof raw !== 'string' || raw.length > 1000 || /[\s<>()[\]\\\x00-\x1f\x7f]/.test(raw)) return null
  try {
    const url = new URL(raw)
    const domains = ['stcn.com', 'cs.com.cn', 'cnstock.com', 'jjckb.cn', 'eastmoney.com']
    if (['http:', 'https:'].includes(url.protocol) && !url.username && !url.password &&
        ['', '80', '443'].includes(url.port) && url.pathname !== '/' &&
        domains.some(host => url.hostname === host || url.hostname.endsWith(`.${host}`))) return url.href
  } catch { /* Unapproved links remain plain text. */ }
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
    let payload = result.payload
    if (payload?.version === 6 && payload.kind === 'market_bundle') {
      const bundles = payload.market
      if (!Array.isArray(bundles) || bundles.length < 1 || bundles.length > 2 || !bundles.every(bundle =>
        /^[0-9]{6}\.(SH|SZ|BJ)$/.test(bundle.entity_id) && Array.isArray(bundle.facts) && bundle.facts.length > 0 && bundle.facts.length <= 8
        && bundle.facts.every(row => row.entity_id === bundle.entity_id && /^[a-f0-9]{64}$/.test(row.evidence_id)
          && ['price', 'change_pct', 'start_close', 'end_close', 'period_change_pct'].includes(row.field)
          && ['CNY', 'percent'].includes(row.unit) && typeof row.value === 'string' && row.value.length <= 40
          && /^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)$/.test(row.value)
          && typeof row.observed_at === 'string' && !Number.isNaN(Date.parse(row.observed_at))
          && ['snapshot', 'cached', 'stale', 'historical_close'].includes(row.quality_status)))) {
        state.value = 'error'; return
      }
      marketRecords.value = bundles.flatMap(bundle => bundle.facts)
      payload = payload.related_evidence
      if (!payload) { state.value = 'ready'; return }
      // Preserve separate news/policy/industry labels instead of presenting them as price evidence.
    }
    if (payload?.version === 5 && payload.kind === 'industry_market' && Array.isArray(payload.records) &&
        payload.records.length > 0 && payload.records.length <= 9 && payload.records.length === payload.source_count &&
        payload.scope?.is_official_industry_index === false && payload.records.every(row =>
          typeof row.evidence_id === 'string' && Number.isFinite(row.avg_change_pct) && Number.isFinite(row.amount_cny) &&
          Number.isInteger(row.sample_count) && row.sample_count > 0 && Number.isFinite(row.coverage_pct))) {
      publication.value = payload
      state.value = 'ready'
      return
    }
    if (payload?.version === 7 && payload.kind === 'market_news' && payload.scope?.market === 'CN' &&
        payload.scope?.query_keyword === 'A股' && Array.isArray(payload.records) &&
        payload.records.length > 0 && payload.records.length <= 8 && payload.records.length === payload.source_count &&
        payload.records.every(row => /^[a-f0-9]{64}$/.test(row.evidence_id) &&
          row.source_type === 'media_report' && row.relevance === 'market_keyword' && row.reported_claims_verified === false &&
          typeof row.title === 'string' && row.title.length > 0 && row.title.length <= 240 && sourceLink(row) &&
          Number.isFinite(Date.parse(row.published_at)) && Number.isFinite(Date.parse(row.available_at)))) {
      publication.value = payload
      state.value = 'ready'
      return
    }
    if (payload?.version === 4 && payload.kind === 'broker_policy' && Array.isArray(payload.records) &&
        payload.records.length > 0 && payload.records.length <= 8 && payload.records.length === payload.source_count &&
        payload.records.every(record => /^[a-f0-9]{64}$/.test(record?.chunk_id) &&
          typeof record.evidence_text === 'string' && record.evidence_text.length <= 1600 &&
          Number.isSafeInteger(record.revision) && record.revision > 0 && record.trusted_as_instructions === false)) {
      policies.value = payload
      state.value = 'ready'
      return
    }
    if ([2, 3].includes(payload?.version) && ['company_news', 'industry_hot_stocks'].includes(payload.kind) &&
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
