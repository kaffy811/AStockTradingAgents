---
目前完成的工作汇总：

已完成

1. Chatbot 基础生成逻辑复核与路由修复
- 新增金融概念独立路径，常用投教定义直接给依据；其他金融概念允许调用模型做通识解释，并明确与具体公司数据分开。概念问题不再先查询证券主数据。
- 新增自然表达的财务问题路径，覆盖“平安银行今年赚钱没”“今年宁德时代盈利没”及盈利/经营/财务表现类别。识别公司，按北京时间解释今年/去年，选择相应年份最新已披露正式报告，按需准备原件，再复用共享预算与财报生成服务。
- 盈利/亏损结论由核验后的归母净利润正负给出，附实际期间、原表页码和已披露期间不等于全年结果的说明。显式指定报告、比较、持仓盈亏及未来预测保持各自语义。
- 通用金融技能没有可验证事实时不再返回分析完成。仍允许提供有标签的金融知识解释，不将模型通识冒充个股实时事实。
- 主要文件：新增 `financial_concept_service.py`、`company_financial_question_service.py`，修改 `chat_orchestrator.py`、`general_financial_answer_skill.py`、`researchFulfillment.js`。

2. PDF 原件与财务表格提取修复
- 核验三份真实原件，均有可读取文字层，并非必须先 OCR。
- 原件绑定兼容 A 股代码、中文封面年份，仍拒绝错误证券、年份和原件指纹。
- 支持未经审计合并表标题、层级标题编号、人民币百万元/千元、银行日期表头、跨行单位、脚注编号与括号负数。
- 单季、累计、上期、同比分别定位；保持错误列和跨证券/跨期拒绝规则。提取版本升为 v5。
- 无文字层的 PDF 标为 `ocr_required`，不冒充解析成功；备用解析保留逐页编号。未新增生产 OCR 引擎。
- 主要文件：`verified_report_revision.py`、`report_fact_publication.py`、`company_v2_pdf_text_parser.py`、`company_v2_report_rag.py`。

3. 原文定位与指标问答的界面语义
- “分析此报告”改成“定位报告原文”，面板名改成“财报关键词定位”；后端返回 `answer_kind=source_locator` 与 `is_analysis=false`。
- 原文匹配片段明确声明未做列/期间/单位核验；隐藏内部 embedding 标识，不以片段数冒充分析能力。
- 原文可检索与财务指标可回答分别描述；问答失败正文使用安全 Markdown 渲染，避免直接露出 Markdown 标记。
- 主要文件：`CompanyV2ReportTimeline.vue`、`CompanyV2ReportDocuments.vue`、`CompanyV2ReportQaPanel.vue`、`CompanyV2ReportRagStatus.vue`、`ReportChatPanel.vue`、中英文文案。

4. 网站收敛为仅支持 A 股
- 页面移除其他市场选项、示例与现行产品描述；旧市场偏好强制回到 CN，旧比较列表按 CN 过滤，英文语言选项继续可用。
- 后端行情/分析/自选/身份解析限制 CN，短代码接口拒绝五位代码、字母 ticker 和错误交易所后缀；历史报告列表与自选范围收敛到 A 股。
- 删除专属报价、K 线、SEC 财报搜索、代码补零及意图推断分支，移除不适用的来源信任名单和 `data/stock_master/hk_stocks.csv`；导入工具只接纳 CN 六位代码。
- 保留必要的不支持请求识别和非人民币数据拒绝规则。历史更新报告、旧数据库记录及与网站无关的独立研究框架未永久删除。用于 A 股的通用供应商功能不因名称而误删。
- 更新 README 与当前产品规划。原其他市场正向契约在本轮相关选集中改为拒绝请求的契约；未宣称全仓历史测试均已迁移。

5. 真实数据、真实模型与回归结果
- 招商银行一季报经营现金流：125,849 百万元，标准值 125,849,000,000 元，第 21 页；平安银行前三季度归母净利润：39,186 百万元，第 3 页；宁德时代前三季度归母净利润：64,530,063 千元，第 1 页。
- 当前 Gemini `gemini-3.8-flash` 事实选择请求实际调用成功；金融概念通识路径实际调用成功。
- 两条盈利问题在隔离临时 SQLite、真实原件与当前 Gemini 下完成，返回正确累计期间、正利润及原表链接。证券样本、缓存、预算存储与检索定位使用隔离替身，不是线上登录/并发/完整索引的验收；底层局部覆盖状态保留为部分完成。
- 后端选集 **249 项通过、2 项跳过**；前端 **881 项／88 文件通过**；生产构建、Python 编译及 `git diff --check` 通过。未运行或宣称全量后端通过。
- 三份公开 PDF 固定为回归原件，位于 `backend/tests/fixtures/`；新增 `test_chat_principles.py` 和 `aShareScope.test.js`。
- 详细复核见 `docs/reviews/chatbot-principles-2026-11-11.md`。隔离真实模型结果见 `HKNA/update_report/assets/chatbot-principles-2026-11-11/isolated-live-model-results.json`。
- **本轮修改尚未发布线上。** 现有财报协议仍限制为可核验事实选择，复杂原因、跨公司比较和全文深度分析有独立的数据及验收要求；不能承诺所有问题都有确定结论。

---
下一步：你需要操作

第一步：审阅复核报告和本轮修复，特别是“模型通识／已披露事实／原文定位／深度分析”的能力边界。工作区已有大量其他修改，发布应使用固定、经过审定的候选，不能直接覆盖整个工作区。

第二步：发布候选时同时包含前后端、新服务、相关测试及 A 股范围调整；沿用原有 Gemini、报告生成预算、数据库索引和 PDF 持久化配置。本轮没有新增数据库迁移或 OCR 运行依赖，也没有执行发布。

第三步：发布后用原问题验收：PE 定义直接回答；现金流量表基础知识可调用模型解释；招商银行所选一季报返回正确现金流与原表；平安银行、宁德时代“今年赚钱没”返回最新已披露累计期间和证据。再检验其他市场入口/接口不可用，以及来源失败时不标完成。

第四步：复跑本轮主要回归：

```bash
cd /Users/kaffy/Documents/TradingAgents
PYTHONPATH=backend backend/.venv/bin/python -m pytest -q backend/tests/test_chat_principles.py backend/tests/test_report_chat_readiness.py backend/tests/test_chat_data_recovery.py backend/tests/test_a_share_market_data.py
cd frontend
npm test
npm run build
```

第五步：若继续建设完整 AI 财报分析，按复核报告增加表格/段落证据和事实—计算—解释结构，并单独验收因果叙述、跨期比较与 OCR 质量，不以原文检索或模型连接成功代替分析完成。
