// Account-scoped recovery intent. A reload only reads; recovery POST is explicit.
const UUID = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/
const SCOPE = /^[a-f0-9]{64}$/
const name = owner => `ta_private_report_pending:${owner}`

export function loadReportIntent(storage, owner) {
  if (!SCOPE.test(owner || '')) return null
  try {
    const value = JSON.parse(storage.getItem(name(owner)) || 'null')
    if (!value || !UUID.test(value.requestKey) || !['generation', 'question', 'retry'].includes(value.kind)) return null
    if (value.kind === 'generation' && !SCOPE.test(value.target)) return null
    if (value.kind !== 'generation' && !UUID.test(value.target)) return null
    if (value.kind === 'question' && (typeof value.question !== 'string' || !value.question.trim() || value.question.length > 1000)) return null
    if (value.kind === 'question' && (typeof value.publication !== 'boolean' ||
      (value.previousJobId != null && !UUID.test(value.previousJobId)))) return null
    if (value.kind === 'retry' && (!Number.isSafeInteger(value.generation) || value.generation < 0)) return null
    return value
  } catch { return null }
}

export function saveReportIntent(storage, owner, value) {
  if (!SCOPE.test(owner || '')) throw new Error('尚未确认当前账号，请刷新后重试。')
  storage.setItem(name(owner), JSON.stringify(value))
  return value
}

export function clearReportIntent(storage, owner) {
  if (SCOPE.test(owner || '')) storage.removeItem(name(owner))
}

export const userJobStateLabel = status => ({
  queued: '等待处理', running: '正在分析', cancelled: '已取消', failed: '处理失败',
  partial: '部分草稿，仍有缺项', draft_ready: '草稿已生成，待独立验收',
}[status] || '尚未开始')

export function userReportError(code) {
  return ({
    USER_ANALYSIS_DISABLED: '当前账号尚未开放生成和追问。',
    ANALYSIS_PHASE_BUDGET_INSUFFICIENT: '财报入口已开放；当前额度不足，生成暂时暂停。',
    ANALYSIS_PAID_EXECUTION_DISABLED: '财报入口已开放；生成和追问暂时暂停，不会启动新任务。',
    ANALYSIS_PHASE_BUDGET_REQUIRED: '预算配置尚未就绪，尚未启动新任务。',
    ANALYSIS_PHASE_PROVIDER_HALTED: '本轮模型验收已停止，需先核定服务错误；不会自动重试。',
    ANALYSIS_ACTIVE_LIMIT: '已有任务正在处理，请先查看或取消原任务。',
    ANALYSIS_IDEMPOTENCY_CONFLICT: '恢复信息与原请求不同，请先刷新已有任务。',
    USER_ANALYSIS_NOT_FOUND: '这份任务不属于当前账号或已不可读取。',
    USER_ANALYSIS_SOURCE_NOT_READY: '原件或数据尚未通过准备检查。',
    USER_ANALYSIS_SOURCE_WITHDRAWN: '原报告已撤回，这条回答暂不可读取。',
    USER_ANALYSIS_CONVERSATION_SCOPE_MISMATCH: '对话与当前报告版本不一致，请回到原报告提问。',
    ANALYSIS_RETRY_NOT_REGISTERED: '这条失败任务不支持直接恢复，请核对失败原因。',
    ANALYSIS_PROVIDER_PAYMENT_REQUIRED: '模型服务返回支付错误，本轮已停止。',
    ANALYSIS_QUOTA_EXCEEDED: '本轮达到预算限制，已停止继续调用。',
  })[code] || '暂时无法完成操作，请先刷新原任务；页面不会自动重新申请。'
}
