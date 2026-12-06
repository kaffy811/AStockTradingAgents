# TradingAgents Chatbot 第十轮收尾复验

2026-11-09 · `release/demo-staging` · 工作树基线 `e457475a99acd7c6d475d27abb379854fc741206`。开发报告列出的 23 个文件指纹全部匹配。复验范围为三项原始反例、既有 Chat 回归及本地浏览器入口。 [开发记录](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/update_194.md) · [第十轮原评审](/Users/kaffy/Documents/TradingAgents/docs/reviews/chatbot_review_2026-11-09_r10.md) · [本次复验清单](/Users/kaffy/Documents/TradingAgents/docs/reviews/chatbot_review_2026-11-09_r10_recheck_reproductions.json)

## 1. 执行摘要

第十轮原 1 项 P0、2 项 P1 全部关闭。扣非基本 EPS 和损坏原件恢复均用正式半年报复验。另复现 1 项 P1，仓库默认生产构建的 Company V2 缺少独立问财报入口。目标部署、真实模型和负载仍待验收。当前使用范围限于人工核对的个人研究。

## 2. 调用链与原问题复验

```text
主 Chat / 独立问财报 → 确认证券与报告期 → 检索定位页
  → 校验登记原件及封面 → 匹配表主体、指标、期间与单元格
  → 生成事实 ID → 模型或无会话答案缓存选择 ID
  → 代码生成正文和引用 → API，或提交快照后发布 SSE
原件恢复 → 下载入口共用报告行锁 → 验证同版本字节 → 原子替换并登记
入口风险 → 默认 Company V2 未挂载独立问财报
```

| 原问题 | 独立复验 |
|---|---|
| R10-01 · P0 · 母公司续表继承合并状态 | 编号、无括号和主体不明等标题的同页与跨页反例通过。888.88 元未进入 Copilot 正文和引用、主 Chat SSE 或快照。显式合并续表需重新建立本表期间和列映射。 [状态重置](/Users/kaffy/Documents/TradingAgents/backend/app/services/report_fact_publication.py:452) · [同页跨页回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r10.py:38) · [SSE 和快照回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r10.py:67) |
| R10-02 · P1 · 扣非基本 EPS 被普通基本 EPS 替代 | 两个入口对贵州茅台 2025 年半年报返回 **36.17 元/股**。独立入口 HTTP 证据为 PDF 第 5 页、布局提取第 29 行、第 1 列，完整标签延续到下一行。缺少扣非单元格时返回证据不足。 [指标映射](/Users/kaffy/Documents/TradingAgents/backend/app/services/report_fact_publication.py:168) · [缺失单元格回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r10.py:101) · [正式原件第 5 页](https://static.cninfo.com.cn/finalpage/2025-08-13/1224462930.PDF#page=5) |
| R10-03 · P1 · 损坏登记原件无法恢复 | 两个下载服务均从正式巨潮 HTTPS 地址恢复原指纹，Copilot 恢复读取合并经营活动现金流净额 **13,119,061,031.33 元**。这组使用真实 HTTPS 和替代数据库。隔离 PostgreSQL 的并发回归使用受控 HTTPS 响应，两个入口只发起一次下载。同一 HTTPS 地址返回异版本时，回归验证保留原指纹并拒绝发布。 [原子写入与版本校验](/Users/kaffy/Documents/TradingAgents/backend/app/services/report_pdf_storage.py:61) · [拒绝异版本回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r10.py:146) · [真实并发回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r10.py:191) |

## 3. 问题清单

| # | 严重度 | 维度 | 位置 | 问题描述 | 事实／推断 | 影响 | 修复建议 |
|---|---|---|---|---|---|---|---|
| R10-C01 | P1 | A/D | `StockDetailView.vue` 的公司 Tab 与 `companyTabVersion` | 仓库默认生产构建选中 Company V2，独立问财报只挂载在旧版公司面板。 | 【事实】隔离 Chrome 使用同一构建访问 `/stocks/CN/600519`，点击公司后加载了 V2 公司资料，页面没有问财报入口。加 `?company_v2=0` 后可提问并展开证据。【推断】采用相同构建配置的部署会出现同样差异。 | 双入口的默认部署验收受阻。独立 API 和主 Chat 已分别跑通。 | 在 Company V2 复用现有问财报组件，或提供显式入口。若产品范围明确将独立问财报限定在旧版，注明入口并按该范围验收。 |

默认构建配置与两个组件分支的对应证据如下。 [生产构建配置](/Users/kaffy/Documents/TradingAgents/frontend/.env.production:2) · [公司版本条件](/Users/kaffy/Documents/TradingAgents/frontend/src/views/StockDetailView.vue:264) · [公司 Tab 分支](/Users/kaffy/Documents/TradingAgents/frontend/src/views/StockDetailView.vue:144) · [旧版问财报挂载点](/Users/kaffy/Documents/TradingAgents/frontend/src/components/CompanyFundamentalsPanel.vue:353)

```dotenv
VITE_COMPANY_TAB_VERSION=v2
```

```vue
<CompanyV2View
  v-if="companyTabVisited && market && symbol && useCompanyV2Tab && !companyV2TabFailed"
  :embedded="true"
  @load-error="onCompanyV2LoadError"
/>
```

## 4. 验证与评分

| 项目 | 独立结果 |
|---|---|
| 后端 | 定向 58 文件，**1,131 通过、5 跳过**。5 项环境用例已在下一行隔离套件中运行。 |
| PostgreSQL | 17.11 私有套接字，R7 至 R10 共 **92 通过**，其中 **5 项**连接真实数据库。 |
| 前端与迁移 | 定向 8 文件，**110 通过**。生产构建及 Alembic 离线升降级通过，唯一 head 为 `u9v0w1x2y3z4`。 |
| Chrome | 157.0.8103.38，仓库生产构建与正式 PDF，使用替代登录、数据库、检索、模型和缓存。旧版公司页的问财报和证据展开、主 Chat SSE、断线后重试通过。 |
| 缓存覆盖 | 浏览器页面提交带会话 ID，答案缓存注入分支命中 **0 次**。同一隔离服务用无会话 API 请求命中 **1 次**，注入的 888.88 元未发布，响应由原件生成。另有缓存旧事实 ID 的后端回归。 [浏览器请求](/Users/kaffy/Documents/TradingAgents/frontend/src/components/fundamentals/ReportChatPanel.vue:326) · [缓存准入](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_chat_copilot_agent.py:1331) · [旧事实 ID 回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r9.py:157) |
| 固定负载 | 开发报告记录替代环境并发 8 的热缓存 P95 **3.15 秒**。本次沿用该基线作为开发记录，目标部署 P95 待测。 [开发负载记录](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/update_194.md:35) |

评分限于已验的个人研究路径。

| 维度 | 得分 | 理由 |
|---|---:|---|
| 逻辑链条 | 8/10 | 正文、引用和快照可追到登记原件，默认公司页仍有入口缺口。 |
| A 股领域正确性 | 7/10 | 续表主体和扣非 EPS 反例关闭，历史修订与供应商时点仍待补证。 |
| LLM 工程 | 8/10 | 模型与缓存只选事实 ID，真实模型对抗覆盖待验。 |
| 代码质量 | 8/10 | 下载复用同一校验及写入逻辑，真实并发通过，目标环境性能待测。 |
| 安全合规 | 7/10 | 旧缓存注入、篡改拒绝和证据回放已有回归，目标部署登录链待验。 |

多 Agent 辩论、投票、交易执行和具体交易规则在本次收尾复验为 N/A，范围是已实现的研究问答、财报事实及原件恢复。

## 5. 收尾顺序

1. 关闭 R10-C01。复用 `ReportChatPanel`，保持现有证券代码、会话和同一发布接口。目标浏览器在无查询参数的默认公司页验证入口、提问、引用展开，以及主 Chat 的独立通过结果。
2. 固定目标部署候选及配置，使用独立测试凭据完成真实登录、正式索引与真实模型对抗。覆盖错主体、伪造数字、未知事实 ID、证据回放、缓存和断线。
3. 在同一目标候选复跑并发 1、4、8 的冷、热负载，记录 P50/P95、超时、拒绝率和模型 token。按实际场景与先前放行关口核对。 [放行关口](/Users/kaffy/Documents/TradingAgents/docs/reviews/chatbot_review_2026-11-07_r5.md:182)

默认入口的浏览器回归可从下列断言开始。

```javascript
await page.goto('/stocks/CN/600519')
await page.getByRole('button', { name: '公司', exact: true }).click()
await expect(page.locator('.company-v2-page .rcp-textarea')).toBeVisible()
```

## 6. 待核实与放行边界

目标部署配置和目标浏览器的实测结果未提供，无法判断是否同样缺独立入口。历史财报与复权因子的修订版本、东方财富报价的可验证观察时点仍待供应商取样。当前限于人工核对的个人研究，对外投研及自动决策暂缓。本次交付为复验记录，候选业务文件和部署配置保持原样。
