<template>
  <main class="full-report" data-testid="full-report-analysis">
    <header>
      <RouterLink to="/research" class="back">返回研究</RouterLink>
      <h1>全文深度分析</h1>
      <p class="notice">内部 AI 分析草稿，未经人工复核</p>
      <p v-if="!run" class="muted">指标问答、原文定位和全文分析分别提供。这里的进度表示实际处理情况，不代表自动验收或发布完成。</p>
    </header>
    <p v-if="error" role="alert" class="error">{{ error }}</p>
    <details v-if="catalog.length" class="card controls" :open="!run" aria-label="选择财报">
      <summary>报告选择与生成操作</summary><div class="controls-body">
      <label for="full-report-select">选择原件</label>
      <select id="full-report-select" v-model="selected" :disabled="busy || active" @change="chooseReport">
        <option v-for="item in catalog" :key="item.build_id" :value="item.build_id">
          {{ item.identity.ts_code }} · {{ item.identity.title }} · {{ item.physical_pages }} 页
        </option>
      </select>
      <button :disabled="!selected || busy || active" @click="start(false)">{{ run ? '恢复本轮结果' : '开始内部分析' }}</button>
      <button v-if="run && !active" class="secondary" :disabled="busy" @click="start(true)">重新生成一轮</button>
      </div>
    </details>
    <p v-else-if="!loading && !error" class="card">尚无已准备的原件。请先完成原件归档和逐页准备。</p>
    <section v-if="run" class="card" aria-live="polite">
      <div class="row"><h2>{{ run.identity?.title }}</h2><span class="state">{{ analysisStateLabel(run.status) }}</span></div>
      <details><summary>查看处理进度与任务操作</summary>
      <p>原件 {{ run.total_pages }} 页 · 工作包 {{ run.processed_units || 0 }} / {{ run.total_units }} · {{ stageLabel }}</p>
      <progress :value="analysisProgress(run)" max="100" aria-label="全文工作包处理进度" />
      <p class="muted">工作包处理结束后，还需进行章节解读、跨章综合和声明检查。</p>
      <div class="row actions">
        <button v-if="active" class="secondary" :disabled="busy" @click="cancel">取消任务</button>
        <button v-if="run.status === 'failed' && run.retryable" :disabled="busy" @click="retry">恢复已登记的失败轮次</button>
        <button class="secondary" :disabled="busy" @click="refresh">刷新状态</button>
        <button v-if="run.result" class="secondary" @click="printReport">打印草稿</button>
      </div>
      </details>
      <p v-if="run.error_code" role="alert">{{ errorLabel(run.error_code) }}。已保存的检查点仍会保留。</p>
      <p v-if="run.requires_regeneration" class="notice">这份结果使用旧规则，已保留供回查。继续分析请重新生成一轮。</p>
      <p v-if="run.assurance" class="muted">AI 研究辅助 Beta 按自动校验及运行验收单独判断；本轮内部草稿尚未发布，未经人工复核。</p>
      <details><summary>审核缺口（{{ run.readiness?.blockers?.length || 0 }}）</summary>
        <ul><li v-for="gap in run.readiness?.blockers" :key="gap">{{ gap }}</li></ul>
        <p>以上保留原专业审核状态；AI 研究辅助 Beta 有独立验收条件。本页结果仅限内部核对。</p>
      </details>
    </section>
    <template v-if="run?.result && run.mode !== 'followup'">
      <section class="card report-summary" aria-label="经营与盈利摘要">
        <div class="row"><h2>先看经营与盈利</h2><span class="state">{{ contentStateLabel }}</span></div>
        <p v-if="contentState === 'unassessed'" class="notice">旧快照未按本版内容契约验收，历史草稿仅供回查。</p>
        <p v-else-if="contentState === 'partial'" class="notice">部分主题证据或解释不足，不能视为完整分析。</p>
        <p v-else class="muted">内容前置检查通过；Beta 还需独立 AI 复验及运行验收。</p>
        <dl class="summary-grid">
          <div v-for="key in ['operations', 'profit_quality', 'material_risks']" :key="key">
            <dt>{{ groupLabels[key] }}</dt><dd>{{ run.result.synthesis.groups[key]?.text || '尚无通过校验的结论，请查看主题缺口。' }}</dd>
          </div>
        </dl>
        <p class="muted">{{ run.identity?.ts_code }} · 报告期末 {{ run.identity?.period_end || '待核对' }} · 披露日期 {{ run.identity?.disclosure_date || '待核对' }} · 待专业复核</p>
        <details v-if="run.result.content_gaps?.length"><summary>内容缺口（{{ run.result.content_gaps.length }}）</summary>
          <ul><li v-for="gap in run.result.content_gaps" :key="gap.topic_id">{{ gap.label || gap.topic_id }}：证据或解释尚不充分</li></ul>
        </details>
      </section>
      <section class="card" aria-label="关键数据及口径"><h2>报告期与同期关键数据</h2>
        <p v-if="!comparisons.length" class="muted">此快照尚无可展示的同口径同比计算。不能从文字或同值候选推定同期数据。</p>
        <div class="table-scroll" v-else><table><thead><tr><th>指标</th><th>报告期</th><th>同期</th><th>代码计算同比</th></tr></thead><tbody>
          <tr v-for="group in comparisons" :key="group.key"><th>{{ metricLabels[group.calculation.operands?.[0]?.metric] || '核验指标' }}</th>
            <td>{{ group.calculation.operands?.[0]?.value }} 元<br><small>{{ group.calculation.operands?.[0]?.period_start }} 至 {{ group.calculation.operands?.[0]?.period_end }}</small></td>
            <td>{{ group.calculation.operands?.[1]?.value }} 元<br><small>{{ group.calculation.operands?.[1]?.period_start }} 至 {{ group.calculation.operands?.[1]?.period_end }}</small></td>
            <td>{{ group.calculation.value_decimal }}%<br><a href="#calculation-evidence">核对 {{ group.candidates.length }} 个来源候选</a></td></tr>
        </tbody></table></div>
        <p class="muted">仅展示同公司、同修订、同主体、币种、单位和期间口径的数据；负基数不直接称为增长率。</p>
      </section>
      <div class="reading-layout">
        <nav class="chapter-nav" aria-label="分析目录"><a href="#cross-chapters">跨章节综合</a>
          <a v-for="chapter in run.result.chapters" :key="chapter.module" :href="`#chapter-${chapter.module}`">{{ moduleLabels[chapter.module] }}</a>
          <a href="#calculation-evidence">计算及来源</a><a href="#report-records">审核与版本</a>
        </nav>
        <div class="reading-content">
          <section id="cross-chapters" class="card"><h2>跨章节综合</h2>
            <p class="muted">{{ run.result.coverage.processed_pages }} 页文本已进入工作包；全文处理、主题覆盖与专业审核分别验收。</p>
            <p v-if="run.result.coverage.source_denominator_verified" class="muted">已按原页核对两路文本覆盖；同一页的不同文本投影不作为两份独立经济证据。</p>
            <p v-else class="muted">旧快照尚未按本版原页文本覆盖规则验收。</p>
            <article v-for="(claim, group) in run.result.synthesis.groups" :key="claim.claim_id">
              <h3>{{ groupLabels[group] }}</h3>
              <p v-if="run.result.synthesis_coverage?.find(g => g.group === group)?.status !== 'supported'" class="muted">此组尚未通过本版主题与跨章关联检查。</p>
              <ClaimContent :claim="claim" :identity="run.identity" />
            </article>
            <p v-if="Object.keys(run.result.synthesis.groups).length < 4">部分综合结论未通过声明检查，保留缺口，不补写结论。</p>
          </section>
          <section v-for="chapter in run.result.chapters" :id="`chapter-${chapter.module}`" :key="chapter.module" class="card chapter">
            <details :open="chapter.module === 'M02'"><summary class="chapter-title">{{ moduleLabels[chapter.module] }}</summary>
              <ul v-if="run.result.topic_coverage" class="topic-list"><li v-for="topic in topicsFor(chapter.module)" :key="topic.topic_id">
                {{ topic.label }} · {{ topic.status === 'supported' ? '有依据的解释' : topic.status === 'scope_limited' ? '本季报范围有限，保留判断边界' : topic.status === 'not_applicable' ? '有依据的不适用' : '证据或解释待补' }}
              </li></ul>
              <article v-for="claim in chapter.claims" :key="claim.claim_id"><ClaimContent :claim="claim" :identity="run.identity" /></article>
              <p v-if="!chapter.claims.length" class="muted">本章节尚无通过检查的解释。</p>
              <details v-if="chapter.gaps.length"><summary>本章核验记录（{{ chapter.gaps.length }}）</summary><pre>{{ JSON.stringify(chapter.gaps, null, 2) }}</pre></details>
            </details>
          </section>
          <section v-if="calculationRows.length" id="calculation-evidence" class="card"><h2>系统计算与来源候选</h2>
            <p class="muted">代码复算与行身份确认分别核验。同值仅合并展示，每个操作数、事实 ID 和原表来源均保留，不能据此自动批准。</p>
            <article v-for="group in calculationRows" :key="group.key">
              <h3>{{ formulaLabels[group.calculation.formula_id] || '代码计算' }}</h3>
              <p><strong>{{ group.calculation.value_decimal }}{{ group.calculation.unit === 'percent' ? '%' : group.calculation.unit === 'CNY' ? ' 元' : ' 倍' }}</strong> · {{ group.calculation.period_start }} 至 {{ group.calculation.period_end }}</p>
              <details><summary>核对全部 {{ group.candidates.length }} 个来源候选</summary>
                <div v-for="calculation in group.candidates" :key="calculation.calculation_id" class="evidence">
                  <p v-for="operand in calculation.operands" :key="operand.fact_id">
                    {{ metricLabels[operand.metric] || '核验指标' }}：{{ operand.value }} {{ unitLabels[operand.unit] || '单位待核对' }} · {{ scopeLabels[operand.scope] || '主体待核对' }} · {{ basisLabels[operand.basis] || '期间口径待核对' }}<br>
                    {{ operand.period_start || '时点' }} 至 {{ operand.period_end }}<br>
                    <a v-for="e in operand.evidence" :key="e.evidence_id" :href="fullAnalysisEvidenceUrl(run.identity,e.pdf_sha256,e.page_start)" target="_blank" rel="noopener noreferrer">PDF 物理第 {{ e.page_start }} 页 · 行 {{ e.row_index }} / 列 {{ e.column_index }} · 原值 {{ e.raw_value }} {{ e.raw_unit }}</a>
                    <span v-for="source in operand.table_sources || []" :key="source.evidence_id" class="source-context">
                      行：{{ source.row_label || '待核对' }} · 列：{{ source.column_label || '待核对' }} · 单位：{{ source.raw_unit }}<br>
                      表头：{{ source.header?.column_path?.join(' | ') || '待核对' }}<br>{{ source.raw_row }}
                    </span>
                    <small v-if="!operand.table_sources?.length">旧快照未保存结构化表头，请打开原表核对行列。</small>
                    <small class="fingerprint">事实 ID {{ operand.fact_id }}</small>
                  </p>
                </div>
              </details>
            </article>
          </section>
          <section id="report-records" class="card"><h2>原件、审核与版本</h2>
            <p>内部草稿，不构成投资建议。模型支持度检查不代替真实人员独立复核。</p>
            <details><summary>查看版本与不可变快照</summary><p class="fingerprint">快照 {{ run.result_sha256 }}<br>PDF {{ run.result.binding.pdf_sha256 }}<br>轮次 {{ run.run_id }}<br>内容契约 {{ run.result.content_contract_version || '未按本版验收' }}</p></details>
            <details><summary>逐页清单及质量状态</summary><ul><li v-for="page in run.result.coverage.page_ledger" :key="page.physical_page">第 {{ page.physical_page }} 页 · {{ page.quality_status }} · {{ page.refs.length }} 个文本块</li></ul></details>
          </section>
        </div>
      </div>
      <section class="card followup-controls"><h2>基于这份快照追问</h2>
        <p class="muted">只使用本轮财报证据，不包含最新行情或新闻，也不读取其他报告的会话。</p>
        <form @submit.prevent="ask"><label for="snapshot-question">你的问题</label>
          <textarea id="snapshot-question" v-model="question" maxlength="1000" rows="3" :disabled="busy || followupActive" />
          <button :disabled="!question.trim() || busy || followupActive">提交追问</button>
        </form>
        <p v-if="followupRun" aria-live="polite">{{ analysisStateLabel(followupRun.status) }}</p>
        <p v-if="followupRun?.error_code" role="alert">{{ errorLabel(followupRun.error_code) }}</p>
        <article v-for="claim in followupRun?.result?.claims || []" :key="claim.claim_id"><ClaimContent :claim="claim" :identity="run.identity" /></article>
        <p v-if="followupRun?.result && !followupRun.result.claims.length">这份快照没有足够证据回答，未生成额外结论。</p>
      </section>
    </template>
    <section v-if="run?.mode === 'followup' && run.result" class="card"><h2>快照追问</h2>
      <p>{{ run.result.question }}</p>
      <article v-for="claim in run.result.claims" :key="claim.claim_id"><ClaimContent :claim="claim" :identity="run.identity" /></article>
      <a :href="`/research/full-report?run=${encodeURIComponent(run.parent_run_id)}`">回到原分析快照</a>
    </section>
  </main>
</template>

<script setup>
import { computed, defineComponent, h, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { calculationGroups, contentStatus, formulaLabels, metricLabels, basisLabels, scopeLabels, unitLabels } from '../utils/fullReportPresentation.js'
import { analysisCatalog, startFullAnalysis, readFullAnalysis, cancelFullAnalysis, retryFullAnalysis, askAnalysisFollowup,
  fullAnalysisEvidenceUrl, analysisProgress, analysisStateLabel } from '../api/fullAnalysis.js'

const route = useRoute(), router = useRouter()
const catalog = ref([]), selected = ref(''), run = ref(null), error = ref(''), busy = ref(false), loading = ref(true)
const question = ref(''), followupRun = ref(null)
let followupRequest = null
let timer, disposed = false, refreshing = false
const active = computed(() => ['queued', 'running'].includes(run.value?.status))
const followupActive = computed(() => ['queued', 'running'].includes(followupRun.value?.status))
const stageLabel = computed(() => ({ queued: '等待工作进程', chapters: '全文处理', unit: '逐包处理', chapter: '章节解读', support: '声明支持度检查', result: '保存结果' }[run.value?.stage] || analysisStateLabel(run.value?.status)))
const groupLabels = { operations: '经营变化', profit_quality: '盈利质量', cash_capital: '现金与资本', material_risks: '重大风险' }
const moduleLabels = { M01: '业务与经营模式', M02: '经营变化', M03: '盈利质量', M04: '现金与融资', M05: '资产质量', M06: '债务与资本', M07: '研发、投资与分红', M08: '治理及重大事项', M09: '审计与会计政策' }
const kindLabels = { reported: '披露事实', issuer_explanation: '公司解释', judgment: '系统判断', hypothesis: '待验证假说' }
const calculationRows = computed(() => calculationGroups(run.value?.result?.calculations))
const comparisons = computed(() => calculationRows.value.filter(g => g.calculation.formula_id === 'year_on_year_change'))
const contentState = computed(() => contentStatus(run.value?.result))
const contentStateLabel = computed(() => ({ unassessed: '内容尚未按本版验收', partial: '内容局部可用', ready: '内容前置检查通过' }[contentState.value]))
const topicsFor = module => (run.value?.result?.topic_coverage || []).filter(t => t.module === module)
function errorLabel(code) {
  if (code === 'ANALYSIS_QUOTA_EXCEEDED') return '本轮已到预算上限，模型调用已停止'
  if (code === 'ANALYSIS_PROVIDER_PAYMENT_REQUIRED') return '模型接口返回 402，请核对运行项目与计费状态；本轮已停止，不会自动重试'
  if (code === 'ANALYSIS_PROVIDER_RATE_LIMITED') return '模型接口暂时限流，本轮已停止；可恢复已登记的失败轮次'
  if (code === 'ANALYSIS_PROVIDER_UNAVAILABLE') return '模型接口暂时不可用，本轮已停止，不会自动重试'
  if (code.includes('PROCESSOR_CHANGED') || code.includes('RULES_CHANGED')) return '分析规则已更新，请重新生成一轮'
  if (code.includes('PROVIDER')) return '模型暂未返回可确认的完整结果，本轮已停止'
  return '本轮处理失败，请核对原件及任务记录'
}
// Vue renders text nodes only. Generated Markdown/HTML and arbitrary links are never executed.
const ClaimContent = defineComponent({ props: ['claim', 'identity'], setup(props) {
  return () => h('div', { class: 'claim' }, [
    h('span', { class: 'kind' }, kindLabels[props.claim.kind]), h('p', props.claim.text),
    props.claim.reasoning && h('p', { class: 'reasoning' }, `判断依据：${props.claim.reasoning}`),
    h('p', { class: 'muted' }, `限制：${props.claim.limitations}`),
    h('details', [h('summary', '查看原表依据'), ...props.claim.evidence.map(e => h('div', { class: 'evidence' }, [
      h('a', { href: fullAnalysisEvidenceUrl(props.identity, e.pdf_sha256, e.page), target: '_blank', rel: 'noopener noreferrer' }, `原件第 ${e.page} 页`),
      h('blockquote', e.quote),
      e.table_context && h('details', [h('summary', '核对表头、单位与完整原表行'),
        h('p', { class: 'muted' }, '原件表格引文，仅作定位；未转换成已准入的财务事实。'),
        ...e.table_context.rows.map(row => h('div', { class: 'table-context' }, [
          h('p', `PDF 物理第 ${e.table_context.physical_page} 页 · 原表行 ${row.source_line}`),
          h('pre', row.header.excerpt), h('pre', row.unit_evidence.excerpt), h('pre', { class: 'raw-row' }, row.raw_row),
        ])),
      ]),
      e.fact_binding && h('div', { class: 'table-context' }, [
        h('p', `行：${e.fact_binding.row_label || '未记录'} · 列：${e.fact_binding.column_label || '未记录'}（第 ${e.fact_binding.column_index} 列）`),
        h('p', `期间：${e.fact_binding.period_start || '时点'} 至 ${e.fact_binding.period_end} · ${basisLabels[e.fact_binding.basis] || '期间口径待核对'} · ${scopeLabels[e.fact_binding.scope] || '主体待核对'}`),
        h('p', `原值：${e.fact_binding.raw_value} ${e.fact_binding.raw_unit} · 币种：${e.fact_binding.currency === 'CNY' ? '人民币' : '未确认'}`),
        h('p', `表头：${e.fact_binding.header?.column_path?.join(' | ') || '旧记录未保存，请回原件核对'}`),
        h('pre', { class: 'raw-row' }, e.fact_binding.raw_row || e.quote),
        h('p', `PDF 物理第 ${e.page} 页 · 印刷页 ${e.fact_binding.printed_page ?? '未识别'} · 原表行 ${e.fact_binding.row_index}`),
        h('a', { href: fullAnalysisEvidenceUrl(props.identity, e.pdf_sha256, e.page), target: '_blank', rel: 'noopener noreferrer' }, '查看哈希归档原表及邻近行'),
        e.fact_binding.native_cell_locator && h('details', [h('summary', '原表单元格定位'),
          h('pre', JSON.stringify(e.fact_binding.native_cell_locator, null, 2))]),
      ]),
      h('small', { class: 'fingerprint' }, e.block_id),
    ]))]),
  ])
} })

function showError(e) {
  const messages = {
    REPORT_SECURITY_CONFLICT: '问题中的股票与这份报告不一致，请先切换报告。',
    REPORT_SELECTION_CONFLICT: '这里只使用已保存的这份报告，请切换到问题指定的报告。',
    REPORT_SECURITY_DIRECTORY_UNAVAILABLE: '证券名称暂时无法核验，尚未调用模型。',
    ANALYSIS_METRIC_NOT_IN_SNAPSHOT: '这份全文快照暂无该口径的核验数据，请使用问财报核对原表。',
    ANALYSIS_SNAPSHOT_RULES_CHANGED_REGENERATE: '核验规则已更新，请重新生成报告后再追问。',
  }
  error.value = e.status === 403 ? '此功能仅向获准的内部开发账号开放。' : (messages[e.errorCode] || e.message || '暂时无法读取任务，请手动刷新。')
}
async function refresh() {
  if (!run.value?.run_id || refreshing) return
  refreshing = true
  try {
    const data = await readFullAnalysis(run.value.run_id); if (!disposed) run.value = data
    if (followupRun.value?.run_id) { const followup = await readFullAnalysis(followupRun.value.run_id); if (!disposed) followupRun.value = followup }
  }
  catch (e) { if (!disposed) showError(e) }
  finally { refreshing = false }
}
async function start(regenerate) {
  if (busy.value || active.value) return
  if (!regenerate && run.value?.run_id && run.value.build_id === selected.value) { await refresh(); return }
  busy.value = true; error.value = ''
  try {
    const keyName = `panxiao:full-analysis:${selected.value}`
    let key = !regenerate && sessionStorage.getItem(keyName)
    if (!key) { key = crypto.randomUUID(); sessionStorage.setItem(keyName, key) }
    const data = await startFullAnalysis(selected.value, key)
    if (disposed) return
    followupRun.value = null; followupRequest = null; question.value = ''
    run.value = data
    await router.replace({ query: { ...route.query, run: data.run_id } })
    await refresh()
  } catch (e) { showError(e) } finally { busy.value = false }
}
async function cancel() { busy.value = true; try { run.value = { ...run.value, ...await cancelFullAnalysis(run.value.run_id) }; await refresh() } catch (e) { showError(e) } finally { busy.value = false } }
async function retry() { busy.value = true; try { run.value = { ...run.value, ...await retryFullAnalysis(run.value.run_id) }; await refresh() } catch (e) { showError(e) } finally { busy.value = false } }
async function chooseReport() {
  run.value = null; followupRun.value = null; followupRequest = null; question.value = ''; error.value = ''
  await router.replace({ query: { report: catalog.value.find(i => i.build_id === selected.value)?.identity.report_id } })
}
async function ask() {
  if (busy.value || followupActive.value || !question.value.trim()) return
  busy.value = true; error.value = ''
  try {
    if (followupRequest?.question !== question.value.trim()) followupRequest = { question: question.value.trim(), key: crypto.randomUUID() }
    const data = await askAnalysisFollowup(run.value.run_id, followupRequest.question, followupRequest.key)
    followupRun.value = data
    await router.replace({ query: { ...route.query, followup: data.run_id } }); await refresh()
  } catch (e) { showError(e) } finally { busy.value = false }
}
function printReport() {
  const closed = [...document.querySelectorAll('.full-report details:not([open])')]
  closed.forEach(d => { d.open = true }); window.print(); closed.forEach(d => { d.open = false })
}
onMounted(async () => {
  try {
    const response = await analysisCatalog()
    if (disposed) return
    catalog.value = response.items
    selected.value = response.items.find(i => String(i.identity.report_id) === String(route.query.report))?.build_id || response.items[0]?.build_id || ''
    if (/^[a-f\d-]{36}$/i.test(String(route.query.followup || ''))) followupRun.value = { run_id: route.query.followup }
    if (/^[a-f\d-]{36}$/i.test(String(route.query.run || ''))) { run.value = { run_id: route.query.run }; await refresh(); selected.value = run.value.build_id || selected.value }
  } catch (e) { if (!disposed) showError(e) } finally { loading.value = false }
  if (!disposed) timer = window.setInterval(() => { if (active.value || followupActive.value) refresh() }, 2500)
})
onUnmounted(() => { disposed = true; window.clearInterval(timer) })
</script>

<style scoped>
.full-report { max-width: 1200px; margin: 0 auto; padding: 32px 24px 80px; color: var(--text-primary, #202329); }
h1 { font-size: 30px; letter-spacing: -.6px; margin: 20px 0 8px; } h2 { font-size: 20px; margin: 0 0 16px; } h3 { font-size: 17px; }
p { line-height: 1.8; } .muted, small { color: var(--text-secondary, #68717b); font-size: 14px; }
.notice, .kind { color: #805c25; } .notice { font-weight: 600; }
.card { border: 1px solid var(--border-color, #e1e5e9); border-radius: 14px; padding: 24px; margin-top: 24px; background: var(--bg-card, #fff); }
.controls-body { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; margin-top: 16px; } label { width: 100%; font-weight: 600; }
select { flex: 1; min-width: 200px; max-width: 100%; border: 1px solid #cbd1d7; border-radius: 8px; padding: 10px; background: transparent; color: inherit; }
textarea { display: block; box-sizing: border-box; width: 100%; border: 1px solid #cbd1d7; border-radius: 8px; padding: 10px; margin: 12px 0; background: transparent; color: inherit; font: inherit; }
button { background: #2864b4; color: white; border: 1px solid transparent; border-radius: 8px; padding: 10px 16px; cursor: pointer; }
button.secondary { background: transparent; color: inherit; border-color: #cbd1d7; } button:disabled { opacity: .5; cursor: default; }
.row { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; } .actions { justify-content: flex-start; margin: 16px 0; }
.state { font-size: 13px; color: #68717b; } progress { width: 100%; accent-color: #2864b4; }
article + article { border-top: 1px solid #e6e9ec; margin-top: 24px; padding-top: 24px; }
.kind { font-size: 12px; } details { margin-top: 16px; } summary { cursor: pointer; color: #2864b4; }
blockquote { margin: 8px 0; padding-left: 12px; border-left: 2px solid #cbd1d7; line-height: 1.7; font-size: 14px; }
.evidence { padding: 16px 0; } a { color: #2864b4; } pre, .fingerprint { white-space: pre-wrap; word-break: break-all; font-size: 12px; } .error { color: #a73434; }
.reading-layout { display: grid; grid-template-columns: 168px minmax(0, 1fr); gap: 24px; align-items: start; }
.chapter-nav { position: sticky; top: 24px; display: flex; flex-direction: column; gap: 14px; padding-top: 32px; font-size: 14px; }
.chapter-nav a { text-decoration: none; line-height: 1.6; } .reading-content { min-width: 0; }
.chapter details { margin: 0; } .chapter-title { font-size: 19px; font-weight: 600; color: inherit; }
.topic-list { padding-left: 18px; font-size: 13px; color: #68717b; line-height: 1.9; }
.summary-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 24px; }
.summary-grid dt { font-weight: 600; margin-bottom: 10px; } .summary-grid dd { margin: 0; line-height: 1.8; overflow-wrap: anywhere; }
.table-scroll { overflow-x: auto; } table { border-collapse: collapse; width: 100%; text-align: left; font-size: 14px; }
th, td { padding: 12px; border-bottom: 1px solid #e6e9ec; vertical-align: top; }
.table-context { border-left: 2px solid #d5e2f2; padding-left: 14px; } .raw-row { white-space: pre-wrap; word-break: normal; overflow-wrap: anywhere; }
.fingerprint { display: block; } section[id] { scroll-margin-top: 24px; }
.source-context { display: block; white-space: pre-wrap; overflow-wrap: anywhere; font-size: 13px; padding: 8px 0; }
.evidence a { display: block; line-height: 1.8; }
.claim p, .evidence blockquote, .evidence small { overflow-wrap: anywhere; }
@media (max-width: 760px) { .reading-layout { display: block; } .chapter-nav { position: static; flex-direction: row; overflow-x: auto; white-space: nowrap; padding: 20px 0 4px; } .summary-grid { grid-template-columns: 1fr; gap: 18px; } }
@media (max-width: 600px) { .full-report { padding: 20px 16px 60px; } .card { padding: 18px; } h1 { font-size: 26px; } }
@media print { .controls, .actions, .back, progress, form, .chapter-nav { display: none; } .reading-layout { display: block; } .card { border: 0; padding: 0; break-inside: avoid; } .full-report { max-width: none; } details { display: block; } }
</style>
