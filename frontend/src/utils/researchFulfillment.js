const STATUS_VIEWS = Object.freeze({
  fulfilled: {
    title: '已完成研究',
    description: '已获得可验证数据与来源',
    tone: 'success',
    completed: true,
    retryable: false,
  },
  partial: {
    title: '部分完成',
    description: '已展示可验证部分，并列出缺失项',
    tone: 'warning',
    completed: false,
    retryable: true,
  },
  unavailable: {
    title: '当前缺少所需数据',
    description: '本次资料不足以支持完整结论，请查看可用信息与缺失项',
    tone: 'neutral',
    completed: false,
    retryable: false,
  },
  failed: {
    title: '研究执行失败',
    description: '本次执行未产生可验证结论，可稍后重试',
    tone: 'danger',
    completed: false,
    retryable: true,
  },
})

const REASON_MESSAGES = Object.freeze({
  UNKNOWN_REQUEST_INTENT: '请补充希望完成的具体任务，承接上一问时说明要继续的部分。',
  LOSS_ANXIETY_SUPPORT: '已提供一般性的压力与风险梳理，没有核验账户或给出交易决定。',
  REQUEST_EXECUTION_FAILED: '请求暂未完成，没有获得可核验的结果。',
  INDUSTRY_MARKET_LIMITED: '已展示当前覆盖的行业行情样本，不是全市场行业指数排名或买入建议。',
  INDUSTRY_MARKET_LATEST_ONLY: '当前只有较早交易日批次，已注明实际日期，不能当作今天行情。',
  INDUSTRY_MARKET_SNAPSHOT_MISSING: '当前没有可核验的行业行情批次，暂不能给出当日具体名单。',
  INDUSTRY_MARKET_QUERY_FAILED: '行业行情查询暂不可用，可稍后重试。',
  INDUSTRY_MARKET_UNVERIFIED: '本次行业行情样本未通过来源与覆盖检查，没有据此生成具体排名。',
  INDUSTRY_MARKET_STALE: '现有行业行情批次过旧，未当作当前行情展示。',
  COMPANY_OVERVIEW_LIMITED: '已整理可用行情和消息；财报问答暂停，不能据此判断整体财务状况或未来收益。',
  COMPANY_OVERVIEW_UNAVAILABLE: '本次行情与消息均未取得可核验结果，请稍后重试，不能据此判断公司好坏。',
  QUERY_NEEDS_CLARIFICATION: '请补充公司名称或代码，以及希望了解的具体内容。',
  REPORT_QA_DISABLED: '问财报已下线核查，重新验收前不可用。',
  BROKER_POLICY_NOT_CONFIGURED: '当前未接入券商官方规则库，不能核实具体费用或权限。',
  POLICY_SCOPE_REQUIRED: '请确认券商、市场、产品和账户类别，以免套用其他条款。',
  POLICY_EVIDENCE_MISSING: '适用规则中未找到匹配条款，需向券商官方客服核对。',
  POLICY_INDEX_UNAVAILABLE: '规则资料暂不可用，请稍后重试或向券商核对。',
  POLICY_PARTIAL: '只找到部分适用条款，其余内容仍需核实。',
  ACCOUNT_CONNECTOR_REQUIRED: '本产品尚未连接券商账户，未读取个人订单或资产。',
  TRADE_CONNECTOR_NOT_AVAILABLE: '本产品未接入交易接口，本次没有执行交易操作。',
  PERSONAL_TRADE_DECISION: '可以帮助核对客观信息，不能代替用户作个股交易决定。',
  QUOTE_EVIDENCE_REJECTED: '行情未通过标的、单位或时间校验，本次不展示这些数值。',
  QUOTE_UNAVAILABLE: '本次没有取得可核对的报价，不能使用模型记忆补充。',
  QUOTE_NOT_CURRENT: '已有行情快照较早或来自降级数据，不能确认为当前实时价格。',
  TRADE_MEANING_AMBIGUOUS: '请确认询问的是交易权限，还是投资适合性。',
  HISTORICAL_PRICE_SCOPE_REQUIRED: '请确认历史交易日期与报价时点，不能用最新价格代替。',
  UNOBSERVED_FUTURE_PRICE: '未来价格尚未发生，不能作为已知行情查询或保证。',
  POLICY_DATE_REQUIRED: '请确认规则适用日期，不能以当前或未生效版本替代。',
  SECURITY_RESOLUTION_UNAVAILABLE: '暂时无法确认查询对象，请稍后重试或提供完整代码。',
  COMPANY_NEWS_SUBJECT_UNRESOLVED: '请确认公司名称或六位 A 股代码后继续查询新闻。',
  NEWS_WINDOW_NEEDS_CLARIFICATION: '请指定一个时间范围，例如近72小时、近7天、今天或昨天。',
  NO_VERIFIED_COMPANY_NEWS: '本次来源与时间范围内未找到匹配消息，不能据此认定没有新闻。',
  COMPANY_NEWS_QUERY_FAILED: '新闻查询暂不可用，可稍后重试。',
  COMPANY_NEWS_SCOPE_LIMITED: '已展示现有消息；媒体报道与官方披露分别标注，采集覆盖可能不完整。',
  COMPANY_NEWS_SOURCE_PARTIAL: '部分新闻来源暂不可用，已保留其他来源的结果。',
  MARKET_NEWS_SCOPE_LIMITED: '仅展示已检索的A股市场媒体消息，不是全网完整覆盖或实时推送。',
  MARKET_NEWS_UNAVAILABLE: '本次暂未取得可核验的最新市场消息，不能据此认定市场没有消息。',
  COMPANY_NOT_RESOLVED: '请提供公司名称或六位 A 股代码，以便查询该公司的数据。',
  AMBIGUOUS_COMPANY: '当前查询对象不唯一，请确认公司名称或六位 A 股代码。',
  NO_APPROVED_NEWS_SOURCE: '当前没有可用的已批准新闻来源。',
  NO_APPROVED_INDUSTRY_NEWS_SOURCE: '当前没有可用的已批准行业新闻来源。',
  PROVIDER_NETWORK_TIMEOUT: '数据服务响应超时，可稍后重试。',
  PROVIDER_PERMISSION_DENIED: '当前账户暂无该数据权限。',
  DATA_NOT_AVAILABLE: '当前数据范围内没有可验证结果。',
  NO_PERSISTED_CNINFO_EVENTS: '当前已持久化数据中没有可用的官方披露事件。',
  NO_MATCHING_PERSISTED_CNINFO_EVENTS: '当前已持久化数据中没有匹配的官方披露事件。',
  REPORT_RAG_EVIDENCE_NOT_RENDERED: '已找到报告元数据，但暂无可展示的报告证据。',
})

const SAFE_SOURCE_LABELS = Object.freeze({
  CNINFO: '巨潮资讯（CNINFO）',
  TUSHARE: '已授权行情数据',
  'TUSHARE EOD': '已授权行情数据',
})

const COVERAGE_LABELS = Object.freeze({
  industry_market_samples: '同一日线批次、已覆盖申万一级行业的行情可用成分样本',
  company_market_and_news: '本次查询涉及行情快照、近期日线和消息；各项可用性见正文，不含财报自动分析',
  quote_snapshot: '本次查询返回的行情快照，具体时点以报价为准',
  broker_policy: '适用券商、市场、产品、账户类别与生效版本的已审核条款',
  company_news_mixed: '已收录官方公告与媒体关键词检索，非全网完整覆盖',
  market_news_keyword_search: 'A股关键词新闻检索，非全网完整覆盖或实时推送',
  persisted_cninfo_report_metadata: '已持久化的官方公告与报告元数据',
  persisted_cninfo_events: '已持久化的官方披露事件',
  official_company_events: '公司官方披露事件',
  eod: '个股日线行情',
  market_overview: '市场概览',
})

const SENSITIVE_TEXT = /(token|cookie|password|secret|authorization|chunk[_ -]?id|stack\s*trace|traceback|database|table\b|provider\b|supabase|postgres|sql\b)/i

function safeText(value, maxLength = 240) {
  if (typeof value !== 'string') return ''
  const text = value.replace(/[\u0000-\u001f\u007f]/g, ' ').replace(/\s+/g, ' ').trim()
  if (!text || SENSITIVE_TEXT.test(text)) return ''
  return text.slice(0, maxLength)
}

function safeUrl(value) {
  if (typeof value !== 'string') return ''
  try {
    const parsed = new URL(value)
    if (!['http:', 'https:'].includes(parsed.protocol) || parsed.username || parsed.password) return ''
    return parsed.href
  } catch {
    return ''
  }
}

function sourceLabel(raw, url) {
  const normalized = String(raw ?? '').trim().toUpperCase()
  if (SAFE_SOURCE_LABELS[normalized]) return SAFE_SOURCE_LABELS[normalized]
  return url ? '已验证来源' : ''
}

function normalizeSources(metadata) {
  const inputs = [
    ...(Array.isArray(metadata.sources) ? metadata.sources : []),
    ...(Array.isArray(metadata.events) ? metadata.events : []),
  ]
  const seen = new Set()
  return inputs.flatMap((item) => {
    if (!item || typeof item !== 'object') return []
    const url = safeUrl(item.source_url ?? item.url)
    const media = ['news', 'company_overview'].includes(metadata.response_kind) && item.source_type === 'media_report'
    const publisher = safeText(item.source_name ?? item.source ?? item.name, 40)
    const name = media ? (url ? `${publisher || '媒体'}报道原文` : '') : sourceLabel(item.source_name ?? item.source ?? item.name, url)
    if (!name) return []
    const key = `${name}|${url}`
    if (seen.has(key)) return []
    seen.add(key)
    return [{ name, url }]
  })
}

function coverageLabel(value) {
  if (!value) return ''
  if (typeof value === 'string') return COVERAGE_LABELS[value] ?? '已验证数据范围'
  if (typeof value !== 'object') return ''
  const kind = value.kind ?? value.type ?? value.scope
  const base = COVERAGE_LABELS[kind] ?? '已验证数据范围'
  const rawCount = value.count ?? value.event_count
  const count = Number.isInteger(rawCount) && rawCount >= 0 ? `（${rawCount} 项）` : ''
  return `${base}${count}`
}

function normalizeLimitations(metadata, reasonMessage) {
  const raw = Array.isArray(metadata.limitations)
    ? metadata.limitations
    : (metadata.limitation ? [metadata.limitation] : [])
  const values = raw.map((item) => safeText(item)).filter(Boolean).slice(0, 5)
  if (!values.length && reasonMessage) values.push(reasonMessage)
  if (!values.length && metadata.fulfillment === 'partial') values.push('部分数据或字段当前不可用。')
  return values
}

export function researchReasonMessage(reasonCode) {
  return REASON_MESSAGES[reasonCode] ?? (reasonCode ? REASON_MESSAGES.DATA_NOT_AVAILABLE : '')
}

export function researchFulfillmentView(status, reasonCode = '') {
  const key = Object.hasOwn(STATUS_VIEWS, status) ? status : ''
  if (!key) return null
  const base = STATUS_VIEWS[key]
  const reason = researchReasonMessage(reasonCode)
  const retryable = base.retryable || reasonCode === 'PROVIDER_NETWORK_TIMEOUT'
  if (reasonCode === 'REPORT_QA_DISABLED') return { ...base, status: key, reason, title: '问财报已下线', description: '维护与重新验收期间不可用', retryable: false, completed: false, tone: 'neutral' }
  return { ...base, status: key, reason, retryable }
}

const TASK_LABELS = Object.freeze({
  report_qa: '财报问答', quote: '行情', news: '消息', quote_and_news: '行情与消息', company_overview: '公司近况',
  industry_market: '行业行情',
  research_guidance: '研究方法',
  broker_policy: '适用规则', account_status: '账户查询', trade_execution: '交易请求',
  investment_advice: '个人交易判断', loss_support: '亏损与压力梳理',
  broker_education: '术语解释', request_clarification: '明确问题', smalltalk: '交流', out_of_scope: '范围说明',
})
const TASK_STATES = Object.freeze({
  answered: '已回答', partial: '部分回答', needs_clarification: '待确认',
  unavailable: '未完成数据任务', safety_reframed: '已提供安全分析框架', out_of_scope: '超出范围',
})

export function normalizeTaskOutcomes(input) {
  if (!Array.isArray(input) || !input.length || input.length > 8) return []
  const rows = input.filter(row => row && Object.hasOwn(TASK_LABELS, row.kind)
    && Object.hasOwn(TASK_STATES, row.state) && /^[a-z][a-z0-9_]{0,47}$/.test(row.task_id ?? ''))
  if (rows.length !== input.length || new Set(rows.map(row => row.task_id)).size !== rows.length) return []
  return rows.map(row => ({ id: row.task_id, label: TASK_LABELS[row.kind], state: row.state, stateLabel: TASK_STATES[row.state] }))
}

function taskCompletionFor(tasks) {
  if (!tasks.length) return ''
  const states = new Set(tasks.map(row => row.state))
  if (states.size === 1 && states.has('answered')) return 'answered'
  if (states.has('answered') || states.has('partial')) return 'partial'
  if (states.has('needs_clarification')) return 'needs_clarification'
  if (states.size === 1 && states.has('safety_reframed')) return 'safety_reframed'
  if (states.size === 1 && states.has('out_of_scope')) return 'out_of_scope'
  return 'unavailable'
}

function taskPresentation(tasks, metadata) {
  if (!tasks.length) return metadata.task_outcomes ? { completed: false, title: '任务状态待核对', tone: 'neutral', retryable: false } : {}
  if (tasks.every(row => row.state === 'answered')) return {}
  const safety = tasks.every(row => row.state === 'safety_reframed')
  const clarify = tasks.some(row => row.state === 'needs_clarification')
  return { completed: false, retryable: false, tone: 'neutral',
    ...(safety ? { title: '已提供风险梳理', description: '安全回应不代表完成个人买卖决策，也不代表账户事实已核验' }
      : clarify ? { title: '需要补充信息', description: '确认必要条件后继续，不把等待确认标为完成' }
        : tasks.some(row => ['answered', 'partial'].includes(row.state)) ? { title: '仅完成部分任务', description: '可用结果已保留，各项状态分别列出' }
          : tasks.every(row => row.state === 'out_of_scope') ? { title: '当前问题超出服务范围', description: '本次提供范围说明，未完成原任务' }
            : { title: '数据任务未完成', description: '本次尚未取得满足请求的可核验结果' }),
  }
}

export function normalizeResearchMetadata(input = {}) {
  const metadata = input && typeof input === 'object' ? input : {}
  const rawStatus = metadata.fulfillment ?? metadata.research_fulfillment
  const status = Object.hasOwn(STATUS_VIEWS, rawStatus) ? rawStatus : ''
  if (!status) return null

  const reasonCode = Object.hasOwn(REASON_MESSAGES, metadata.reason_code)
    ? metadata.reason_code
    : (metadata.reason_code ? 'DATA_NOT_AVAILABLE' : '')
  const view = researchFulfillmentView(status, reasonCode)
  const reason = view.reason
  const education = metadata.response_kind === 'education'
  const news = metadata.response_kind === 'news' || metadata.route === 'company_news'
  const overview = metadata.response_kind === 'company_overview'
  const industryMarket = metadata.response_kind === 'industry_market'
  const supportKind = ['quote', 'policy', 'support'].includes(metadata.response_kind) ? metadata.response_kind : ''
  const tasks = normalizeTaskOutcomes(metadata.task_outcomes)
  const needsCompany = ['COMPANY_NOT_RESOLVED', 'AMBIGUOUS_COMPANY', 'COMPANY_NEWS_SUBJECT_UNRESOLVED'].includes(reasonCode)
  return {
    ...view,
    ...(supportKind ? {
      responseKind: supportKind,
      title: supportKind === 'quote' ? (status === 'fulfilled' ? '行情查询结果' : status === 'partial' ? '已取得行情快照' : '报价暂不可用')
        : supportKind === 'policy' ? (status === 'fulfilled' ? '适用规则条款' : status === 'partial' ? '已找到部分条款' : '需要核对适用规则')
          : metadata.route === 'smalltalk' ? '已回复' : '当前问题的处理说明',
      description: supportKind === 'policy' ? '具体条件以适用版本原文为准'
        : supportKind === 'quote' ? '报价可能存在延迟，请核对行情时点' : '请查看可用能力与下一步操作',
      retryable: ['POLICY_INDEX_UNAVAILABLE', 'QUOTE_UNAVAILABLE', 'QUOTE_NOT_CURRENT', 'SECURITY_RESOLUTION_UNAVAILABLE'].includes(reasonCode),
    } : {}),
    ...(education ? {
      responseKind: 'education',
      title: status === 'fulfilled' ? '金融知识解答' : '概念解释暂不可用',
      description: status === 'fulfilled' ? '概念说明，不涉及个股实时数据' : '本次未能完成概念解释，可稍后重试',
    } : {}),
    ...(news ? {
      responseKind: 'news',
      title: status === 'partial' || status === 'fulfilled' ? '已整理现有消息' : reasonCode === 'COMPANY_NEWS_QUERY_FAILED' ? '新闻查询暂不可用' : '本次范围内未找到匹配消息',
      description: status === 'partial' || status === 'fulfilled' ? '媒体报道、行业提及与官方公告分别展示' : '请查看本次查询范围与来源状态',
      retryable: reasonCode === 'COMPANY_NEWS_QUERY_FAILED' || reasonCode === 'COMPANY_NEWS_SOURCE_PARTIAL',
    } : {}),
    ...(overview ? { responseKind:'company_overview', title:status === 'unavailable' ? '当前资料不足以整理近况' : '已整理部分行情与消息',
      description:'已展示当前可用信息，并说明尚未覆盖的部分', completed:false, tone:'warning', retryable:false } : {}),
    ...(industryMarket ? { responseKind:'industry_market', title:status === 'unavailable' ? '行业行情暂不可用' : '已整理行业行情线索',
      description:status === 'unavailable' ? '本次未取得满足请求的可核验行业行情，未生成具体排名' : '依据行情样本整理，具体时点与覆盖范围见下文', completed:false,
      retryable:reasonCode === 'INDUSTRY_MARKET_QUERY_FAILED' } : {}),
    ...taskPresentation(tasks, metadata),
    tasks,
    taskCompletion: taskCompletionFor(tasks) || (metadata.task_outcomes ? 'unavailable' : ''),
    ...(needsCompany ? { title: '请确认查询对象', description: '补充公司名称或代码后可继续查询' } : {}),
    ...(reasonCode === 'NEWS_WINDOW_NEEDS_CLARIFICATION' ? { title: '请确认查询时间', description: '补充一个明确的时间范围后可继续查询' } : {}),
    ...(reasonCode === 'REPORT_QA_DISABLED' ? { title: '问财报已下线', description: '原件阅读仍可使用，暂不生成或重试问答', retryable: false } : {}),
    reasonCode,
    asOf: safeText(metadata.as_of, 80),
    coverage: education ? '金融基础知识，不含个股实时数据'
      : industryMarket && status === 'unavailable' ? '本次未取得可展示的行业行情样本' : coverageLabel(metadata.coverage),
    limitations: normalizeLimitations(metadata, status === 'partial' || status === 'unavailable' ? reason : ''),
    sources: normalizeSources(metadata),
  }
}
