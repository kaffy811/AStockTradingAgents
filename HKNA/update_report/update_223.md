---
目前完成的工作汇总：

已完成

1. 江丰电子（300666）和云南锗业（002428）的通用报告发现修复
- 巨潮查询切换 HTTPS；机构标识从官方证券目录按六位代码精确匹配，请求使用 `stock=代码,orgId`。
- 补充“一季度报告／三季度报告”常见标题；排除“披露提示性公告”，防止提示公告替代正文。
- 查询包含当年，以每个报告类型批量覆盖年份并处理分页，替代逐年逐类目重复请求；失败与无报告分开，整体请求设 30 秒上限。
- 批量查询中无年份标题按披露日期推定报告年份；披露日期按北京时间处理；列表按报告期倒序排列。
- 前端默认请求全部定期报告；普通页面保留年报、半年报和季报，自动挂载报告列表。数据库列表排除非正式公告及已知 NNN 占位 PDF，报告列表缓存升级 v3。
- 主要文件：`backend/app/datasource/cninfo_provider.py`、`backend/app/services/cninfo_org_resolver.py`、`backend/app/services/cninfo_report_discovery_agent.py`、`backend/app/routers/company_v2_debug.py`、`frontend/src/components/company-v2/CompanyV2ReportTimeline.vue`、`frontend/src/views/CompanyV2View.vue`。

2. 普通用户准备所选财报的流程
- 新增需登录的 `POST /api/v2/company/CN/{symbol}/reports/{report_id}/prepare`，复用下载、文本解析和索引服务，校验股票归属和披露可用性；已就绪时直接复用。
- “问财报”新增“准备所选财报”，报告卡片的“分析此报告”同样接入准备流程。处理结束重新读取状态并启用输入；切换股票、卸载页面会取消旧请求。
- PDF 解析移入线程，页级文本文件以临时文件替换，保留原文页码；下载、解析、索引错误及超时都有可重试反馈，异常写入服务器日志。
- 前后端状态互相通知：重新发现后刷新可选报告；准备完成后刷新报告列表。准备过程超时上限为后端 100 秒、前端 110 秒。
- 收紧财报问答的输入提示，推荐具体财务指标，避免暗示当前指标问答能够覆盖所有经营叙述、风险因素和分红政策。
- 主要文件：`backend/app/routers/company_v2_report_rag.py`、`backend/app/services/company_v2_pdf_text_parser.py`、`frontend/src/components/fundamentals/ReportChatPanel.vue`、`frontend/src/components/company-v2/reports/CompanyV2ReportQaPanel.vue`、`frontend/src/api/companyV2.js`。

3. 财务展示与刷新
- 修复单期数据已有指标卡、下方仍显示“当前暂无该类数据”的矛盾状态。
- 公司页提供“刷新财务数据”；登录用户的刷新参数向下传递至历史财务和 BaoStock 分年／季度缓存，避免仅刷新最外层后继续读取旧缓存。历史页面缓存升级 v5。
- 保留真实的期间、覆盖不足与缺项提示；没有把旧年度数据标为最新数据，也没有将盘后快照混入历史序列。
- 主要文件：`CompanyV2Section.vue`、`CompanyV2View.vue`、`company_v2_history_service.py`、`history_financial_provider.py`。

4. Chatbot 推荐问题改为按已接入数据生成
- 新增需登录的 `GET /api/v1/chat/suggestions`。推荐依据为近 7 日已同步、通过来源和时间校验的官方公告、实际已可问答的财报，以及当前用户自己的 A 股自选股。
- 每项带依据和日期；更换一批、返回可见页面或切换语言会重新请求。请求失败或没有可用数据时给出状态，不再用固定热点题库填充。
- 通过支持的查询类型生成问题，避免自动推荐当前没有一致预期数据支撑的“哪些公司业绩超预期”。
- 主要文件：新增 `backend/app/services/chat_suggestions.py`，以及 `backend/app/routers/chat.py`、`frontend/src/components/chat/ChatQuickActions.vue`、`frontend/src/api/chat.js`、中英文文案。

5. 验证结果与边界
- 后端定向回归 **59 项通过**，前端 **877 项／87 文件通过**，生产构建通过，`git diff --check` 通过。
- 真实来源只读检查：两只股票各发现 2025 年年报及 2025／2026 年一季报、半年报、三季报，共各 7 份。修正后发现服务分别用时约 14.1 秒、15.6 秒。
- 独立临时 SQLite 数据库和内存索引中，实际下载两只股票的官方 2026 年三季报，完整调用本次准备入口：江丰电子 **21** 个片段，云南锗业 **18** 个片段，均下载／解析成功并保留原文页码。未写入生产数据库，未调用模型。
- 浏览器本机验收使用公开数据回放与模拟准备状态，验证年／半年／季报可见、推荐刷新与填入、准备完成后输入可用。截图不能视为生产服务或真实模型回答验证。
- 截图：`HKNA/update_report/assets/panxiao-report-recovery-ready.png`。
- 另一次扩大后端测试范围时，旧 RAG 桥接测试夹具等待未结束，运行在 54 项已通过时中止。上述 59 项是随后完整结束的相关回归，不是全量后端测试。
- **当前仅完成本机代码修复与验证，未发布到 aastock.cloud，未宣称全市场缺失财务历史已经补齐。** 原始结构化财务源仍有缺项；“业绩超预期”仍需要披露前一致预期数据。推荐新闻的时效取决于已有公告同步任务，不等同全网实时新闻流。

---
下一步：你需要操作

第一步：查看本次实现和测试，确认发布候选包含新增文件 `backend/app/services/chat_suggestions.py`、`backend/tests/test_chat_data_recovery.py`、`frontend/src/tests/chatSuggestions.test.js`。工作区已有大量其他修改；发布时应使用审定候选，不能将整个脏工作区直接覆盖线上。

第二步：按现有发布流程发布前后端。沿用已上线的 PDF 持久化目录、数据库和索引配置；本次没有新增模型配置或数据库迁移。运行环境须继续启用 `ENABLE_REPORT_PDF` 和 `ENABLE_REPORT_RAG`，并使用数据库索引后端。本轮尚未执行发布。

第三步：发布后分别打开两只股票公司页，点击“重新获取”，确认四类报告均存在，选择三季报后点击“准备所选财报”，提问一个财务指标并核对原文页码。点击“刷新财务数据”检查结构化源的实际返回，缺项继续标记缺失。聊天首页检查推荐依据、日期及“换一换”，并核对公告同步任务持续运行。

第四步：复跑本轮新增回归可使用：

```bash
cd /Users/kaffy/Documents/TradingAgents
PYTHONPATH=backend backend/.venv/bin/python -m pytest -q backend/tests/test_chat_data_recovery.py backend/tests/test_report_chat_readiness.py
cd frontend
npm test
npm run build
```
