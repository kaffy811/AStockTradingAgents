<template>
  <main class="beta-report">
    <RouterLink to="/research">返回研究</RouterLink>
    <header><p class="eyebrow">研究辅助 Beta</p><h1>{{ report && ['q1', 'q3'].includes(report.identity.report_type) ? '季度财报全文解读' : 'AI 全文分析' }}</h1>
      <p>未经人工复核。数字和关键结论可回到原件核对。</p></header>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="loading" role="status">正在读取已验收的报告…</p>
    <section v-else-if="!report" class="card">
      <h2>{{ enabled ? '已开放的报告' : '全文分析尚未开放' }}</h2>
      <p v-if="!items.length">目前没有完成全部验收的报告。可继续使用已有的原件阅读和指标问答。</p>
      <ul v-else><li v-for="item in items" :key="item.publication_id">
        <button @click="read(item.publication_id)">{{ item.identity.ts_code }} · {{ item.identity.title }}</button>
      </li></ul>
    </section>
    <template v-else>
      <button class="back" @click="clear">返回报告列表</button>
      <section class="card"><h2>{{ report.identity.title }}</h2>
        <p>{{ report.identity.ts_code }} · 报告期末 {{ report.identity.period_end }}</p>
        <strong>自动分析完成 · 未经人工复核</strong>
        <dl><template v-for="[key, label] in checks" :key="key"><dt>{{ label }}</dt><dd>{{ assuranceStatusLabel(report.assurance[key]) }}</dd></template></dl>
        <p>自动校验与独立 AI 复验不保证财务判断绝对正确，也不构成买卖建议。</p>
        <RouterLink :to="{ name: 'MyFullReports', query: { publication: report.publication_id } }">针对这份报告提问</RouterLink>
      </section>
      <section v-if="report.result.topic_coverage?.some(row => row.status === 'scope_limited')" class="card">
        <h2>这份季报的判断范围</h2>
        <p>已读取本报告全文。以下明细的证据范围有限，保留判断；不代表金额为零、公司没有披露或不存在风险。</p>
        <ul><li v-for="row in report.result.topic_coverage.filter(row => row.status === 'scope_limited')" :key="row.topic_id">
          {{ row.label }}：{{ report.result.scope_limitations?.[row.topic_id]?.reason || '当前季报不足以支持该项明细判断。' }}
        </li></ul>
      </section>
      <section v-for="section in sections" :key="section.title" class="card">
        <h2>{{ section.title }}</h2>
        <p v-if="!section.claims.length">本季报提供的证据范围有限，未补造本章节的经营明细。</p>
        <article v-for="claim in section.claims" :key="claim.claim_id">
          <p class="kind">{{ kinds[claim.kind] || 'AI 判断' }}</p>
          <p>{{ claim.text }}</p><p>{{ claim.reasoning }}</p><p class="muted">{{ claim.limitations }}</p>
          <details><summary>查看原件依据</summary>
            <figure v-for="(evidence, i) in claim.evidence" :key="i"><blockquote>{{ evidence.quote }}</blockquote>
              <a v-if="pdfLink(evidence)" :href="pdfLink(evidence)" target="_blank" rel="noopener noreferrer">查看原件第 {{ evidence.page }} 页</a>
              <p v-if="evidence.table_context">{{ evidence.table_context.raw_row }} · {{ evidence.table_context.unit }}</p>
            </figure>
          </details>
        </article>
      </section>
    </template>
  </main>
</template>

<script setup>
import { computed, onMounted, onBeforeUnmount, ref } from 'vue'
import { fullAnalysisBetaCatalog, readFullAnalysisBeta, fullAnalysisEvidenceUrl } from '../api/fullAnalysis.js'
import { betaReady, assuranceStatusLabel } from '../utils/fullReportAssurance.js'

const items = ref([]), report = ref(null), enabled = ref(false), loading = ref(true), error = ref('')
let disposed = false
const checks = [['automated_data_status', '数据与公式'], ['automated_content_status', '内容与覆盖'],
  ['independent_ai_status', '独立 AI 复验'], ['runtime_verification_status', '运行验收']]
const kinds = { reported: '披露事实', issuer_explanation: '公司解释', judgment: 'AI 判断', hypothesis: '待验证假设' }
const modules = { M01: '公司与业务', M02: '经营变化', M03: '盈利质量', M04: '现金流与利润', M05: '资产质量',
  M06: '负债与资本', M07: '投入与回报', M08: '重大事项', M09: '审计与会计政策' }
const sections = computed(() => report.value ? [
  { title: '跨章节综合', claims: Object.values(report.value.result.synthesis?.groups || {}) },
  ...(report.value.result.chapters || []).map(c => ({ title: modules[c.module] || '分析章节', claims: c.claims })),
] : [])
const pdfLink = evidence => evidence.pdf_sha256 === report.value?.pdf_sha256
  ? fullAnalysisEvidenceUrl(report.value.identity, report.value.pdf_sha256, evidence.page) : ''
function clear() { report.value = null; error.value = '' }
async function read(id) {
  if (loading.value) return
  loading.value = true; error.value = ''; report.value = null
  try {
    const data = await readFullAnalysisBeta(id)
    if (disposed) return
    if (!betaReady(data.assurance)) throw new Error('这份报告暂未完成当前版本验收。')
    report.value = data
  } catch { if (!disposed) error.value = '这份报告暂不可读取，请返回列表刷新。' }
  finally { if (!disposed) loading.value = false }
}
onMounted(async () => {
  try {
    const data = await fullAnalysisBetaCatalog()
    if (!disposed) { items.value = (data.items || []).filter(i => betaReady(i.assurance)); enabled.value = data.enabled === true }
  } catch { if (!disposed) error.value = '暂时无法读取报告列表，请稍后刷新。' }
  finally { if (!disposed) loading.value = false }
})
onBeforeUnmount(() => { disposed = true })
</script>

<style scoped>
.beta-report{max-width:880px;margin:0 auto;padding:24px 20px 80px;color:var(--text-primary,#17202b)}
header{margin:32px 0}.eyebrow,.kind,.muted{color:var(--text-secondary,#64748b)}h1{font-size:30px}h2{font-size:21px}
.card{background:var(--bg-card,#fff);border:1px solid var(--border-color,#e5e7eb);border-radius:18px;padding:24px;margin:20px 0}
p{line-height:1.8}article+article{border-top:1px solid #e5e7eb;margin-top:24px;padding-top:20px}dl{display:grid;grid-template-columns:1fr 1fr;gap:12px}dd{margin:0}
button,a,summary{cursor:pointer}button{padding:10px 14px;border:1px solid #d1d5db;border-radius:10px;background:transparent;color:inherit}
figure{margin:16px 0}blockquote{margin:0 0 12px;padding-left:12px;border-left:2px solid #cbd5e1;white-space:pre-wrap;overflow-wrap:anywhere}
@media(max-width:600px){.beta-report{padding:16px 12px 56px}.card{padding:18px}h1{font-size:26px}}
</style>
