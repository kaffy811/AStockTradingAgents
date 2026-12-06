# i18n 实现说明

## 2026-10-27 英文翻译可靠性修复（最新）

本节替代下文关于“整批成功或失败、仅内存缓存、手动重试”的描述。

- 固定界面文案优先命中本地词典；规则型技术面解读优先命中 `technicalInsightEnglish.js`，无需调用模型。技术卡片的完整渲染已有离线测试。
- `/api/v1/localization/english` 仍要求登录，接收 `{ texts: string[], retry?: boolean }`。按原始顺序逐条返回 `results`：`ready` 含 `text`，`pending` 含 `retry_after_ms`，`failed` 含 `error_code`、`retryable`，校验失败另有安全的 `validation_reason`。重复输入保留重复输出。
- 响应保留 `translations` 数组供兼容使用，但未完成项为 `null`；调用方必须检查 `results`，不能把 `null` 当成原始数据缺失。新前端也接受旧后端完整的 `translations` 响应。
- 翻译在有界后台任务中执行，接口短暂等待 50ms 后即可返回 pending，不再等待整批模型结果或用 25 秒请求超时取消工作。前端自动轮询并逐条更新成功项。
- 后端每批最多 4 条、通常不超过 2400 字符；单条长内容由前端按约 1800 字符切分。每进程最多 2 个模型调用、256 条在途文本；重试按单条处理。并发请求在同一进程按账号和内容去重。
- 前端最多 2 个并发翻译请求；暂时性失败按 1 秒、2 秒退避重试，共最多两次自动重试。pending 轮询不消耗失败重试次数，单条等待上限 120 秒，超过后可手动重试。
- 成功结果立即缓存，其他条目的 JSON、中文残留、数字或标识符校验错误不会丢弃这些成功项。非法整批 JSON/数组长度无法可靠对应输入时仍会拒绝该批，随后单条重试。
- 数字、常见 ISO 日期/时间、证券代码、指标标识符、URL 和 `{placeholder}` 在模型输入中替换为唯一占位符；输出必须逐个保留，再恢复原值并执行原有事实校验。不转换单位、不改写原始报告或新闻、不重新计算财务事实。数字及标识符校验不能证明译文语义全部正确。
- PostgreSQL 新表 `english_translations` 保存已通过校验的英文译文。缓存键由“登录账号 ID＋原文＋目标语言＋翻译版本”的 SHA-256 生成，不存中文原文或凭据。当前版本 `en-v2`；修改原文或版本会自动使用新键。刷新页面和重启服务后可以读取已保存的译文。
- 数据库缓存读取/写入各限 2 秒；缓存异常会记录安全日志并暂缓访问 60 秒，期间继续实时翻译。降级期间的新译文仅在内存；恢复后新任务会重新尝试访问数据库，已成功保存的译文仍可复用。
- 失败分类包括 `TRANSLATION_TIMEOUT`、`TRANSLATION_RATE_LIMITED`、`TRANSLATION_PROVIDER_UNAVAILABLE`、`TRANSLATION_PROVIDER_CONFIG`、`TRANSLATION_VALIDATION_FAILED`、`TRANSLATION_BUSY`。日志只记录分类、原因枚举、条数和键摘要，不输出正文、token 或原始供应商异常。
- 英文模式的新闻请求增加 `language=en-US`。新闻接口在响应后预翻译前 6 条新闻中长度适合的标题、摘要和来源；中文模式不触发预翻译。原始新闻响应不被替换。其余新闻内容接近可视区域时按需翻译。
- `LocalizedText.vue` 为新闻提供可视区域触发、单条重试和用户主动查看原文。原文使用 `v-text`，保持文本渲染；正常英文模式不会自动混入中文。
- 登出、重新接收登录会话和切出英文模式会取消前端在途请求并清理翻译状态，防止迟到响应带入下一会话。导出等待其所需译文完成，失败时阻止下载占位文字。
- 沿用现有 LLM，不新增 Google/DeepL 服务或密钥要求。仍会消耗现有模型 token；本次自动化验证均使用模型替身，没有调用真实付费模型。

### 部署

先在对应环境应用迁移，再重启后端并更新前端资源：

```sh
cd /Users/kaffy/Documents/TradingAgents/backend
.venv/bin/python -m alembic upgrade head
```

新增迁移为 `t8u9v0w1x2y3`，上一个版本为 `s7t8u9v0w1x2`。迁移使用 `CREATE TABLE IF NOT EXISTS`，兼容开发环境 `create_all` 已创建该表的情况。生产环境继续使用原有数据库及模型配置。

前端生产包：

```sh
cd /Users/kaffy/Documents/TradingAgents/frontend
npm run build
```

将新的 `frontend/dist` 部署到现有前端托管位置，随后强制刷新浏览器。使用本地 Vite 开发服务时重启 `npm run dev`，后端按现有启动方式重启。

部署后检查英文股票页：技术指标离线显示；新闻先显示 Translating… 后逐条更新；暂时断网后能重试；刷新页面后命中译文；模型或鉴权不可用时出现对应英文提示和重试入口。

后台任务和去重状态是进程内的，已保存译文在 PostgreSQL 中跨进程复用。服务重启时未完成任务会由后续请求重新提交；多 worker 同时未命中缓存时可能各自发起一次翻译，不保证跨进程任务恰好执行一次。当前没有引入独立任务队列，也没有持续扫描历史新闻的全库回填任务。

### 本次验证

- 前端全量测试：81 个文件、837 项通过。
- 后端相关回归：`test_english_translation_resilience.py`、`test_english_locale_parity.py`、`test_market_io_resilience.py`、`test_beginner_reports.py`，103 项通过。
- `npm run build` 通过（已有的大资源块提示仍存在）。
- 新迁移的 PostgreSQL 离线 SQL 生成通过；未连接线上数据库执行迁移，未验证真实供应商延迟和金融翻译语义质量。

## 2026-10-27 当前行为（优先于下文历史记录）

- 登录页提供中文 / English 下拉框，保存界面与报告语言，并重新配置 Google 按钮的 locale。英文界面强制使用 en-US 报告；其他界面保留独立报告语言。
- `i18n.js` 在英文模式不回退到中文，并同步 HTML lang 与浏览器标题。英文 locale 的语言选项也使用英文名称。
- `frontend/plugins/localizedTemplates.js` 在 Vue 编译前为显示文字、插值、提示属性及 v-html 加入展示层翻译。它不修改表单 value、事件参数、证券代码、API 请求字段或存储数据。
- `englishPresentation.js` 优先使用现有中英词典及 `englishCopy.js`；只对缺少词条的中文源文批量请求 `/api/v1/localization/english`。请求需登录，使用现有 LLM；因此动态翻译可能产生额外模型 token 费用。前后端均使用有界内存缓存，失败时仅显示英文状态并支持重试，不把中文源文混入英文界面。
- 翻译服务只处理展示文字。它拒绝中文残留、非法 JSON、数组长度变化、数字/符号/百分比变化及 URL/占位符丢失；不做新的财务计算或数据补齐。数值核验不能证明全部语义翻译准确，真实模型翻译质量仍需验收。
- ECharts 展示文字和 formatter 结果随语言及翻译结果更新，数值数组不变。复制、Markdown 和 Excel 导出等待翻译；打印等待页面翻译完成。历史报告正文不在数据库中重写。
- `bilingual_query.py` 为已支持的研究命令和常见证券名称提供确定性的英文路由词汇归一化；原始用户消息保留。英文会话代词纳入原有上下文解析，不改变确认流程。未知名称仍需证券主数据解析或用户提供代码，词汇归一化不代表任意自然语言都已验证。
- 四个专业 Agent、普通/组合综合报告、新手报告、LangGraph 及金融问答采用明确的英文输出约束，要求英文标题、公司名称与新闻引文，保留数字、日期、单位、代码、证据与操作确认边界。
- 行业列表按市场与行业代码合并不同来源记录，优先官方完整映射；前端同时去重。食品饮料与银行各保留一个标签，不删除数据库记录或行业内股票。

以下内容保留为早期阶段的实现记录；其中“语言完全独立”“英文允许保留中文原文”和“回退中文”等旧行为已被本节更新。

## 一、两套语言设置的边界

TradingAgents 中存在两套独立的语言控制机制：

| 设置 | 存储键 | 作用范围 | 选择入口 |
|------|--------|----------|---------|
| `settings.language` | localStorage `tradingagents:settings:v1` | 界面固定文案（导航栏、按钮、标签、空状态、提示语等） | ProfileSettingsPanel → "界面语言" |
| `settings.report_language` | 同上 | AI 分析报告正文语言（LLM 生成内容） | ProfileSettingsPanel → "报告输出语言" |

两者完全独立，用户可以自由组合（如：中文 UI + 英文报告）。

---

## 二、UI 语言（settings.language）实现

### 技术方案

- 自定义 `src/utils/i18n.js`：单例 `_locale = ref('zh-CN')`
- 6 个 locale 文件：`zh-CN.js` / `en-US.js` / `zh-TW.js` / `ja-JP.js` / `ko-KR.js` / `es-ES.js`
- `useI18n()` 返回 `{ t, locale, LOCALES }`
- `t(key, vars)` 支持插值（`{count}` / `{n}` 等）
- 切换时写入 localStorage，`main.js` 启动时同步读取（防 FOUC）
- fallback：未翻译的键返回 zh-CN 值

### 覆盖范围（M34 + M35）

| 模块 | 覆盖阶段 |
|------|---------|
| AppHeader / BottomTabBar | M34 |
| ComprehensiveAnalysisView（分析页） | M34 |
| ProfileView + ProfileSettingsPanel | M34 |
| HistoryView + ReportListCard / ReportFilterPanel / ReportCenterStats | M35 |
| WatchlistView + WatchlistStockCard / WatchlistToolbar / WatchlistStats | M35 |
| IndustryHotView + 全部 Industry 组件 | M35 |
| StockCompareView + 全部 Compare 组件 | M35 |

### locale 键命名规则

- 导航：`nav_*` / `tab_*`
- 报告页：`rpt_*`
- 自选股：`wl_*`
- 行业：`ind_*`
- 对比：`cmp_*`
- 设置页：`psp_*`
- Badge 短标签：`badge_*`
- 语言标签：`lang_*`

---

## 三、报告输出语言（settings.report_language）实现

### 流程

```
ProfileSettingsPanel 选择 report_language
  → settings.js 存储
  → ComprehensiveAnalysisView 读取 reportLanguage.value
  → createAnalysisRun / runComprehensiveAnalysisV2 request body: { output_language }
  → backend AnalysisRunRequest / ComprehensiveV2Request field_validator 校验
  → create_run(output_language=...) 写入 AnalysisRun dataclass
  → realtime_runner / langgraph_realtime_runner 透传至 synthesis 方法
  → _build_synthesis_prompt() 追加【输出语言】指令
  → LLM 以目标语言生成报告
  → result metadata["output_language"] 写入
  → createReport() 保存至 DB output_language 列
  → ReportListCard / ReportDetailHeader badge 显示
```

### 支持语言

| 代码 | 名称 | 级别 |
|------|------|------|
| zh-CN | 简体中文 | 默认，完全支持 |
| en-US | English (US) | synthesis 报告完整；single-agent wrapper 已翻译 |
| zh-TW | 繁體中文 | synthesis 报告完整；single-agent wrapper 已翻译 |
| ja-JP | 日本語 | synthesis 报告完整；single-agent wrapper 已翻译 |
| ko-KR | 한국어 | synthesis 报告完整；single-agent wrapper 已翻译 |
| es-ES | Español | synthesis 报告完整；single-agent wrapper 已翻译 |

### Single-agent 报告语言完整度（M37 后完整支持）

| 报告类型 | wrapper 标题/摘要/风险提示 | Agent 主体内容（M37 后） |
|----------|--------------------------|------------------------|
| technical_only | ✅ 目标语言（_SINGLE_AGENT_STRINGS） | ✅ LLM 收到语言指令，主体尽量目标语言 |
| fundamental_only | ✅ 目标语言 | ✅ LLM 收到语言指令 |
| peer_only | ✅ 目标语言 | ✅ LLM 收到语言指令 |
| news_only | ✅ 目标语言 | ✅ LLM 收到语言指令（新闻标题/原文保留原文） |

> **M37 实现**：在四个 Agent 的 `analyze()` / `analyze_async()` 中新增 `output_language` 参数，通过 `language_utils.build_output_language_instruction()` 在 user prompt 末尾追加【输出语言要求】块。zh-CN 时空字符串（零 token），非 zh-CN 时注入语言指令。

> **保留原文规则**：股票名称、股票代码、公司专有名词、新闻标题、财务指标缩写（PE、PB、ROE、MACD、RSI、MA5 等）允许保留原文，其余解释、章节标题、摘要、风险提示使用目标语言。

> **向后兼容**：所有旧调用 `analyze(market, symbol)` 不传 output_language 时默认 zh-CN，行为与 M37 前完全一致。

### DB 持久化

- 列：`analysis_reports.output_language VARCHAR(16) NOT NULL DEFAULT 'zh-CN'`
- Migration：c5e9f12a3b87
- 旧报告自动 fallback zh-CN（server_default 保证）
- 不出现 null 值

---

## 四、Backend prompt 注入方式

在 synthesis prompt 的**用户消息末尾**追加语言指令（非 system prompt），减少对现有约束的干扰：

```
【输出语言】
请使用 {language_label} 撰写本次分析报告。
除股票名称、代码、公司专有名词、新闻标题、财务字段名称可保留原文外，
其余解释、章节标题、摘要、风险提示均应使用 {language_label}。
```

- `zh-CN` 时不追加（默认行为，不引入不必要的 token）
- 指令追加到 `_build_synthesis_prompt()` 和 `_synthesize_tech_fundamental()` 返回值末尾

---

## 五、Frontend badge 设计

| 语言 | ReportListCard badge | ReportDetailHeader badge |
|------|---------------------|------------------------|
| zh-CN | 不显示（默认） | 不显示 |
| en-US | `EN` | `EN` |
| zh-TW | `繁中` | `繁中` |
| ja-JP | `JA` | `JA` |
| ko-KR | `KO` | `KO` |
| es-ES | `ES` | `ES` |
| 未知代码 | fallback 显示原 code | 同左 |

Badge 样式：黄色警示色（`--status-warn-*`），区别于 scope badge（蓝色）和 auto_saved tag（灰色）。

---

## 六、Agent-level 语言指令注入（M37）

### language_utils.py

新建 `backend/app/agents/language_utils.py`，提供：

```python
def build_output_language_instruction(output_language: str | None) -> str:
    # zh-CN → ""  （不引入额外 token）
    # 其他 → 【输出语言要求】块
```

注入策略：
- 追加到 user prompt **末尾**（非 system prompt），减少对已有安全约束的干扰
- system prompt 中的禁止词、分析准则、输出格式保持原样
- 语言指令只说"用 X 语言写"，不修改任何约束逻辑

### 四个 Agent 签名变更

| Agent | 旧签名 | 新签名（向后兼容） |
|-------|--------|-----------------|
| TechnicalAnalystAgent | analyze(market, symbol) | analyze(market, symbol, output_language="zh-CN") |
| FundamentalAnalystAgent | analyze(market, symbol) | analyze(market, symbol, output_language="zh-CN") |
| PeerComparisonAnalystAgent | analyze(market, symbol) / analyze_async(db, market, symbol) | 各加 output_language="zh-CN" |
| NewsAnalystAgent | analyze(market, symbol, hours_back, limit) | analyze(market, symbol, hours_back, limit, output_language="zh-CN") |

### 透传链路

```
settings.report_language
  → ComprehensiveAnalysisView (reportLanguage.value)
  → createAnalysisRun / runComprehensiveAnalysisV2 (output_language 字段)
  → AnalysisRun.output_language (registry)
  → RealtimeAnalysisRunner._do_run → _run_named_agent(output_language)
     → TechnicalAnalystAgent.analyze(output_language)
     → FundamentalAnalystAgent.analyze(output_language)
     → PeerComparisonAnalystAgent.analyze_async(output_language)
     → NewsAnalystAgent.analyze(output_language)
  → synthesis (_build_synthesis_prompt / _synthesize_tech_fundamental)
  → metadata["output_language"] + full_result["output_language"]
  → createReport → DB output_language 列
  → ReportListCard / ReportDetailHeader badge
```

LangGraph 路径：`initial_state["output_language"]` → `_technical/fundamental/peer/news_node` → `state.get("output_language")` → Agent

---

## 七、报告 Markdown 格式统一（M38）

### Agent 子章节标准格式

四个 Agent（Technical / Fundamental / Peer / News）的【输出格式】统一为：
- 移除 Agent 自带的顶级 `# ` 或 `## ` 标题行
- 子章节统一使用三级标题 `### `（如 `### 一、行情概览`）

这样在 single-agent wrapper 结构内形成整洁的三级层次：
```
# 报告标题          ← wrapper 提供
## 一、摘要         ← wrapper 二级节
## 三、核心观察     ← wrapper 二级节
### 一、行情概览    ← Agent 子章节（三级）
### 二、均线与趋势  ← Agent 子章节（三级）
## 四、数据边界     ← wrapper 二级节
```

### REPORT_SECTION_LABELS（language_utils.py）

13 个标签键（6 语言）供 exportMarkdown.js / PrintReportView.vue 使用：

| 键 | 用途 |
|---|---|
| `scope_comprehensive` / `scope_technical_only` / ... | Scope 报告标题 |
| `section_technical` / `section_fundamental` / ... | 子报告 section 标题 |
| `agent_status` / `data_quality` / `no_warnings` | 导出/打印 metadata 文字 |

`report_label(output_language, key)` → fallback to zh-CN。

### extractSummary() 多语言匹配（M38）

新增非 zh-CN 报告摘要节匹配（优先级顺序）：
1. `一、摘要` / `一、核心摘要`（zh-CN / zh-TW）
2. `I. Summary` / `I. Core Summary`（en-US）
3. `I. 要約`（ja-JP）
4. `I. 요약` / `I. 핵심 요약`（ko-KR）
5. `I. Resumen`（es-ES）
6. `二、核心结论`（legacy zh-CN pre-M29）

stop-pattern 改为 `\n#{2,3}\s+`，适配任意语言二 / 三级标题。

## 八、构建状态

- `npm run build`: ✓ 195 modules，0 errors
- `python -m compileall app -q`: ✓ 0 errors
- `alembic current`: ✓ c5e9f12a3b87 (head)
