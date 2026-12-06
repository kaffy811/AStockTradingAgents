<template>
  <main class="my-reports">
    <RouterLink to="/research">返回研究</RouterLink>
    <header><p class="eyebrow">我的研究</p><h1>我的财报</h1>
      <p>选择已准备的报告，查看处理进度与原件依据。你的草稿和提问仅本人可见。</p></header>
    <p v-if="error" role="alert" class="notice">{{ error }}</p>
    <p v-if="loading" role="status">正在读取你的报告…</p>
    <p v-if="!loading && !enabled" class="card">本入口尚未开放生成或追问。你仍可阅读已有任务及已开放的报告。</p>
    <p v-if="!loading && enabled && generationPaused" role="status" class="notice">{{ generationPauseMessage }} 已有任务和已开放报告仍可阅读。</p>
    <section v-if="pending" class="card" aria-label="恢复未确认请求">
      <h2>有一条请求尚未确认</h2><p>请求可能已提交。恢复会沿用原请求，不会重新申请一轮。</p>
      <p v-if="pending.question">{{ pending.question }}</p>
      <button :disabled="busy" @click="submit(pending)">恢复原请求</button>
      <p class="muted">如选择另一轮，原任务可能继续处理；下一次提交会分配新请求。</p>
      <button class="secondary" :disabled="busy" @click="newIntent">准备另一轮请求</button>
    </section>
    <section v-if="enabled" class="card" aria-label="申请报告">
      <h2>选择报告</h2>
      <label for="user-report-source">已准备的原件</label>
      <select id="user-report-source" v-model="selected" :disabled="busy || !!pending">
        <option value="">请选择</option>
        <option v-for="item in items" :key="item.build_id" :value="item.build_id" :disabled="!item.generation_allowed">
          {{ item.identity.ts_code }} · {{ item.identity.title }}{{ item.generation_allowed ? '' : '（暂不可申请）' }}
        </option>
      </select>
      <p v-if="!items.length">目前没有准备完成的可申请报告。</p>
      <button :disabled="!canStart" @click="requestGeneration">申请新的分析草稿</button>
      <p class="muted">生成后的内容仍需独立验收；本操作不会公开发布报告。</p>
    </section>
    <section v-if="jobs.length" class="card" aria-label="我的任务">
      <h2>我的任务与提问</h2>
      <ul><li v-for="item in jobs" :key="item.job_id">
        <button class="task" :disabled="busy" @click="openJob(item.job_id)">
          <strong>{{ item.identity.title }}</strong><span>{{ item.question || '全文分析草稿' }}</span>
          <small>{{ item.requires_regeneration ? '规则已更新' : userJobStateLabel(item.status) }}</small>
        </button>
      </li></ul>
    </section>
    <section v-if="sourcePublication" class="card">
      <h2>{{ sourcePublication.identity.title }}</h2><p>{{ sourcePublication.identity.ts_code }} · 报告期末 {{ sourcePublication.identity.period_end }}</p>
      <p>追问锁定这份已验收报告及其原件版本，每条新回答单独核验。</p>
    </section>
    <section v-if="job" class="card" aria-live="polite" aria-label="任务状态">
      <h2>{{ job.identity?.title }}</h2><p>{{ job.identity?.ts_code }} · 报告期末 {{ job.identity?.period_end }}</p>
      <strong>{{ job.requires_regeneration ? '规则已更新，请核对后重新申请' : job.source_status === 'unavailable' ? '原件或报告暂不可读取' : userJobStateLabel(job.status) }}</strong>
      <p v-if="active">原文已处理 {{ job.processed_units || 0 }} / {{ job.total_units }}，{{ stageLabel }}。处理结束不等于独立验收完成。</p>
      <p v-if="job.error_code" role="alert">{{ userReportError(job.error_code) }}</p>
      <div class="actions">
        <button :disabled="busy || reading" @click="refresh">刷新状态</button>
        <button v-if="active" :disabled="busy" @click="cancel">取消任务</button>
        <button v-if="job.retryable" :disabled="busy || !!pending" @click="requestRetry">恢复已登记的失败任务</button>
      </div>
      <p class="muted">本人私有 AI 草稿，未经独立验收或人工复核，不会自动发布。</p>
    </section>
    <section v-if="job?.result?.boundary_response" class="card"><h2>回答范围</h2><p>{{ job.result.boundary_response.text }}</p></section>
    <section v-for="section in sections" :key="section.title" class="card">
      <h2>{{ section.title }}</h2>
      <article v-for="claim in section.claims" :key="claim.claim_id">
        <p class="eyebrow">{{ kinds[claim.kind] || 'AI 判断' }}</p>
        <p>{{ claim.text }}</p><p>{{ claim.reasoning }}</p><p class="muted">{{ claim.limitations }}</p>
        <details><summary>核对原件</summary>
          <figure v-for="(evidence, i) in claim.evidence || []" :key="i">
            <blockquote>{{ evidence.quote }}</blockquote>
            <a v-if="pdfLink(evidence)" :href="pdfLink(evidence)" target="_blank" rel="noopener noreferrer">查看原件第 {{ evidence.page }} 页</a>
          </figure>
        </details>
      </article>
    </section>
    <section v-if="canAsk" class="card" aria-label="针对报告提问">
      <h2>针对这份报告提问</h2>
      <p>仅使用所选报告版本，不混入其他股票、最新行情或其他账号的对话。</p>
      <label for="user-report-question">问题</label>
      <textarea id="user-report-question" v-model="question" rows="3" maxlength="1000" :disabled="busy || !!pending" placeholder="例如：报告期内经营现金流与利润有什么差异？" />
      <button :disabled="busy || !question.trim() || !!pending" @click="requestQuestion">提交问题</button>
    </section>
  </main>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { userReportCatalog, startUserReport, readUserReport, cancelUserReport, retryUserReport, askUserReport,
  readFullAnalysisBeta, fullAnalysisEvidenceUrl } from '../api/fullAnalysis.js'
import { betaReady } from '../utils/fullReportAssurance.js'
import { loadReportIntent, saveReportIntent, clearReportIntent, userJobStateLabel, userReportError } from '../utils/reportUserIntent.js'

const route = useRoute(), router = useRouter()
const UUID = /^[a-f0-9-]{36}$/
const enabled = ref(false), loading = ref(true), busy = ref(false), reading = ref(false), error = ref('')
const items = ref([]), jobs = ref([]), selected = ref(''), job = ref(null), question = ref(''), pending = ref(null)
const sourcePublication = ref(null), ownerScope = ref('')
const generationPaused = ref(false), pauseCode = ref('')
const generationPauseMessage = computed(() => userReportError(pauseCode.value || 'ANALYSIS_PAID_EXECUTION_DISABLED'))
let disposed = false, timer = null, requestSequence = 0
const active = computed(() => ['queued', 'running'].includes(job.value?.status))
const canStart = computed(() => enabled.value && !generationPaused.value && !busy.value && !pending.value && !active.value && items.value.some(i => i.build_id === selected.value && i.generation_allowed))
const sourceId = computed(() => sourcePublication.value?.publication_id || job.value?.source_publication_id ||
  (job.value?.kind === 'generation' ? job.value?.job_id : job.value?.source_job_id))
const isPublication = computed(() => !!(sourcePublication.value?.publication_id || job.value?.source_publication_id))
const canAsk = computed(() => enabled.value && !generationPaused.value && !active.value && !!sourceId.value && !job.value?.requires_regeneration &&
  job.value?.source_status !== 'unavailable' && (isPublication.value || job.value?.status === 'draft_ready'))
const stageLabel = computed(() => ({ unit: '正在处理原文', support: '正在核对声明', chapter: '正在解读章节', result: '正在保存结果' }[job.value?.stage] || '正在核验章节与综合结论'))
const kinds = { reported: '披露事实', issuer_explanation: '公司解释', judgment: 'AI 判断', hypothesis: '待验证假设' }
const modules = { M01: '公司与业务', M02: '经营变化', M03: '盈利质量', M04: '现金流', M05: '资产质量', M06: '负债与资本', M07: '投入与回报', M08: '重大事项', M09: '审计与会计政策' }
const sections = computed(() => {
  const result = job.value?.result
  if (!result || job.value?.requires_regeneration) return []
  if (job.value.kind === 'followup') return [{ title: '本报告快照回答', claims: result.claims || [] }]
  return [{ title: '跨章节综合', claims: Object.values(result.synthesis?.groups || {}) },
    ...(result.chapters || []).map(c => ({ title: modules[c.module] || '分析章节', claims: c.claims || [] }))]
})
const pdfLink = e => e.pdf_sha256 === job.value?.pdf_sha256
  ? fullAnalysisEvidenceUrl(job.value.identity, job.value.pdf_sha256, e.page) : ''

function remember(value) {
  try {
    pending.value = saveReportIntent(sessionStorage, ownerScope.value, { ...value, requestKey: crypto.randomUUID() })
    return pending.value
  } catch {
    error.value = '无法保存本次恢复信息，尚未提交；请检查浏览器存储后重试。'
    return null
  }
}
function newIntent() { clearReportIntent(sessionStorage, ownerScope.value); pending.value = null; error.value = '' }
function updateList(data) { jobs.value = [data, ...jobs.value.filter(j => j.job_id !== data.job_id)] }
async function openJob(id) {
  if (busy.value) return
  sourcePublication.value = null
  clearTimeout(timer)
  ++requestSequence
  reading.value = false
  job.value = null
  await router.replace({ name: 'MyFullReports', query: { job: id } })
  await fetchJob(id)
}
async function fetchJob(id) {
  if (disposed || reading.value || !UUID.test(id || '')) return
  const sequence = ++requestSequence
  reading.value = true
  clearTimeout(timer)
  try {
    const data = await readUserReport(id)
    if (disposed || sequence !== requestSequence) return
    job.value = data
    updateList(data)
    if (['queued', 'running'].includes(data.status)) timer = setTimeout(() => fetchJob(id), 1500)
  } catch (e) {
    if (!disposed && sequence === requestSequence) {
      if (job.value) job.value = { ...job.value, result: null }
      error.value = userReportError(e.errorCode)
    }
  } finally { if (!disposed && sequence === requestSequence) reading.value = false }
}
async function refresh() { error.value = ''; if (job.value) await fetchJob(job.value.job_id) }
async function submit(intent) {
  if (busy.value || !intent) return
  busy.value = true; error.value = ''
  try {
    let data
    if (intent.kind === 'generation') data = await startUserReport(intent.target, intent.requestKey)
    else if (intent.kind === 'question') data = await askUserReport(intent.target, intent.question, intent.requestKey,
      { publication: intent.publication, previousJobId: intent.previousJobId || null })
    else data = await retryUserReport(intent.target, intent.generation, intent.requestKey)
    if (disposed) return
    if (!UUID.test(data?.job_id || '')) throw new Error('Unconfirmed job')
    clearReportIntent(sessionStorage, ownerScope.value); pending.value = null
    question.value = ''; sourcePublication.value = null
    job.value = data; updateList(data)
    await router.replace({ name: 'MyFullReports', query: { job: data.job_id } })
  } catch (e) {
    if (!disposed) error.value = e.status ? userReportError(e.errorCode) : '提交状态尚未确认，请恢复原请求；页面不会自动重新申请。'
  } finally { if (!disposed) busy.value = false }
  if (!disposed && job.value) await fetchJob(job.value.job_id)
}
function requestGeneration() { if (canStart.value) submit(remember({ kind: 'generation', target: selected.value })) }
function requestQuestion() {
  if (canAsk.value && question.value.trim()) submit(remember({ kind: 'question', target: sourceId.value,
    publication: isPublication.value, question: question.value.trim(), previousJobId: job.value?.kind === 'followup' && job.value.status === 'draft_ready' ? job.value.job_id : null }))
}
function requestRetry() { if (job.value?.retryable) submit(remember({ kind: 'retry', target: job.value.job_id, generation: job.value.generation })) }
async function cancel() {
  if (busy.value || !active.value) return
  busy.value = true; error.value = ''
  try {
    const result = await cancelUserReport(job.value.job_id)
    if (disposed) return
    job.value = result; updateList(job.value); clearTimeout(timer)
  }
  catch { error.value = '取消状态尚未确认，请刷新原任务核对。' }
  finally { busy.value = false }
}
onMounted(async () => {
  try {
    const data = await userReportCatalog()
    if (disposed) return
    enabled.value = data.enabled === true; ownerScope.value = data.owner_scope || ''
    generationPaused.value = data.generation_paused === true; pauseCode.value = data.pause_code || ''
    items.value = data.items || []; jobs.value = data.jobs || []
    pending.value = loadReportIntent(sessionStorage, ownerScope.value)
    const recovered = pending.value && pending.value.kind !== 'retry' && jobs.value.find(j => j.request_key === pending.value.requestKey)
    if (recovered) { clearReportIntent(sessionStorage, ownerScope.value); pending.value = null; await openJob(recovered.job_id) }
    else if (UUID.test(route.query.job || '')) await fetchJob(route.query.job)
    else if (UUID.test(route.query.publication || '')) {
      const publication = await readFullAnalysisBeta(route.query.publication)
      if (!betaReady(publication.assurance)) throw new Error('Unverified publication')
      if (!disposed) sourcePublication.value = publication
    }
  } catch (e) { if (!disposed) error.value = userReportError(e.errorCode) }
  finally { if (!disposed) loading.value = false }
})
onBeforeUnmount(() => { disposed = true; ++requestSequence; clearTimeout(timer) })
</script>

<style scoped>
.my-reports{max-width:880px;margin:0 auto;padding:24px 20px 80px;color:var(--text-primary,#17202b)}
header{margin:32px 0}h1{font-size:30px;letter-spacing:-.03em}h2{font-size:20px}.eyebrow,.muted{color:var(--text-secondary,#64748b)}
.card{margin:20px 0;padding:24px;border:1px solid var(--border-color,#e2e8f0);border-radius:18px;background:var(--bg-card,#fff)}
p{line-height:1.8}.notice{padding:14px 18px;border-radius:12px;background:var(--bg-card,#f1f5f9)}
button,select,textarea{font:inherit;color:inherit;border:1px solid var(--border-color,#cbd5e1);border-radius:10px;padding:11px 14px;background:transparent}
button{cursor:pointer}button:disabled{opacity:.5;cursor:not-allowed}label{display:block;margin:16px 0 8px}select,textarea{display:block;width:100%;box-sizing:border-box;margin-bottom:16px}
ul{padding:0;list-style:none}.task{display:flex;flex-direction:column;align-items:start;gap:8px;text-align:left;width:100%;margin-top:10px;overflow-wrap:anywhere}
.actions{display:flex;gap:12px;flex-wrap:wrap;margin:16px 0}article+article{border-top:1px solid #e2e8f0;margin-top:24px;padding-top:20px}
figure{margin:16px 0}blockquote{margin:0 0 12px;border-left:2px solid #cbd5e1;padding-left:12px;white-space:pre-wrap;overflow-wrap:anywhere}summary{cursor:pointer}
@media(max-width:600px){.my-reports{padding:16px 12px 56px}.card{padding:18px}h1{font-size:26px}}
</style>
