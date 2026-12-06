---
目前完成的工作汇总：

已完成

1. **R9-01 · 核对原件与单元格后才生成事实 ID**
   - 独立问财报与主 Chat 共用同一个事实目录。Copilot 按报告 ID 刷新数据库记录，核对证券、报告期、报告类型和披露日期，再读取官方 HTTPS 下载流程登记的本地 PDF。只有实际 SHA-256 与登记指纹一致，且封面证券代码、年份和报告类型匹配，才解析相应页。
   - 检索结果和检索缓存只提供页码提示。每条事实证据记录原件 SHA-256、提取器版本、页码、行列、原值和单位。正常回答、模型超时和答案缓存均从当前目录确定性渲染。同一链接登记新版本会使旧事实 ID 失效。原件被替换但登记指纹未更新时，缓存也无法发布。
   - 官方 PDF 下载禁用重定向并拒绝含凭据的 URL。历史 HTTP 记录须从允许域名的 HTTPS 地址重新下载成功后才登记 HTTPS 地址。 [原件校验](../../backend/app/services/verified_report_revision.py#L121) · [反例回归](../../backend/tests/test_chat_review_r9.py#L114)

2. **R9-02 · 显式识别表格主体**
   - 标准化空格、全半角及断行表头。合并、母公司和未知主体分别建状态。新表重置期间、单位和列映射，歧义列、错位附注及冲突单元格不生成事实。明确问母公司口径时，合并单元格无法满足请求。 [表格与列解析](../../backend/app/services/report_fact_publication.py#L248) · [主体反例回归](../../backend/tests/test_chat_review_r9.py#L210)

3. **R9-03 · 区分基本与稀释每股收益**
   - 基本和稀释 EPS 分别匹配字段、表格单元格和事实 ID。没有稀释 EPS 单元格时返回证据不足。实际披露中两个数值相等时仍保留各自的出处。 [请求和事实匹配](../../backend/app/services/report_fact_publication.py#L405) · [EPS 反例回归](../../backend/tests/test_chat_review_r9.py#L255)

```mermaid
flowchart TD
    Q[独立问财报或主 Chat] --> S[锁定证券、报告和披露时点]
    S --> O[核对登记原件的指纹和封面]
    S --> R[检索页码提示]
    O --> C[定位单元格并核对主体、指标、期间和单位]
    R --> C
    C -->|通过| I[生成当前版本的事实 ID]
    C -->|证据不足| U[说明证据缺失]
    I --> P[核验模型或缓存所选 ID]
    P --> A[生成正文与可回放证据]
    I -->|模型超时| A
```

4. **候选验证**
   - 后端 56 个文件 **1,083 项通过、4 项环境用例默认跳过**，含本轮新增 24 项 R9 回归。使用隔离 PostgreSQL 17.11 复跑 R7 至 R9 **52 项通过**，其中 4 项使用真实数据库，临时实例已清理。
   - 前端 8 个文件 **110 项通过**，生产构建通过。Alembic 证据迁移离线升降级通过，唯一 head 为 `u9v0w1x2y3z4`。
   - 使用贵州茅台 2025 年半年报原件运行 Copilot，数据库记录与模型选 ID 采用固定替代件。原件 SHA-256 为 `c80fb7180169469053c396e65315414368bcfa9f1f1d4e3bf793c8fb327e6b0c`。现金流量净额 **13,119,061,031.33 元**来自 PDF 第 32 页、布局提取第 28 行第 2 列。基本和稀释 EPS 均为 **36.18 元/股**，分别来自 PDF 第 30 页第 24 行和第 25 行的第 2 列。包含伪造金额的检索正文没有进入发布结果。 [贵州茅台 2025 年半年报原件](https://static.cninfo.com.cn/finalpage/2025-08-13/1224462930.PDF)
   - 数值覆盖取决于是否有登记原件、可定位页和明确口径。缺原件、未校验的历史 HTTP 文件、纯扫描件及无法唯一定位的表格会返回证据不足。本轮使用固定模型选择器。真实模型对抗、正式索引覆盖、目标浏览器、固定负载、历史修订与东方财富观察时点待验。当前限于人工核对的个人研究。 [第九轮评审与验收条件](../../docs/reviews/chatbot_review_2026-11-08_r9.md#L98)
   - 工作树基线为 `release/demo-staging@e457475`。以下 SHA-256 用于独立复评比对本轮候选实现及回归。

```text
ab1453943c985b29ba7eb4f2f5908337e3cce4a84ce89685dfb24a5c1a0d69ca  backend/app/agent/report_chat_cache.py
d1fa9078c66971bc272a947babd997ad67b89a234e48e83bbefa50d088a49e13  backend/app/agent/report_chat_copilot_agent.py
713637f1f70e35706d85ad70d4d0cda0a86e5a70bd4d671a219cfbec1671685a  backend/app/services/company_v2_report_pdf_service.py
85979accc9ad4b0a842e684fa3e5b256532483b1ee035071340682a2c26a1bc7  backend/app/services/report_fact_publication.py
40da57396e14c7b96bddbb0a7dbb3e28789d2dc8061a992e0d8f2da565d19ff3  backend/app/services/report_pdf_download_service.py
a0fbf47209afcb8bdb3b88522f574ade384b1ecf7236058e7f4a3fbfc93585e1  backend/app/services/verified_report_revision.py
b36c00597ec9b56ca53e62883f35472831c0c2e0ea85d32242327a725e39a042  backend/tests/fundamental/test_phase6e_report_pdf_download_parse_ai.py
bdb45c8be76b6d6d299129b3552966f5c1725c8224403207f57135cfb5dba5c4  backend/tests/fundamental/test_phase6j_report_chat_copilot.py
7cf08d08bbccbc44585cfbd38aaf475cc143114ba83961ed0b55ec438ee622aa  backend/tests/fundamental/test_phase6u_report_chain_alignment.py
4027c201b48550cbf20832f8e9231820f3559fdb68ce30d30f62f62cc811ae06  backend/tests/report_revision_fixtures.py
648eecdde73e6f0108128e915198ab5a756751857f9deea3227c0965d8f47db2  backend/tests/test_chat_r8_accuracy.py
a7ff9ff093684008b6245eac0dbbedac12279f6ef73ef32cc4be88f126436c67  backend/tests/test_chat_review_hardening.py
d3bcf545219ede407df9bd786963b1ecfc2d82ad6507ae56aa8052afada8209c  backend/tests/test_chat_review_r5.py
75ba6e3121a3a454da04f0a547651f17a5b6256acb36b0c259e97c854ba86496  backend/tests/test_chat_review_r6.py
c6849dd61df9755d6f04281d38eb51c6e98417b9c6252cc3c5260a41e70ee4a4  backend/tests/test_chat_review_r8.py
aaf24bd1584dded810763a4184aa8acb4c02aa005c969e9007d7cc38f24f512d  backend/tests/test_chat_review_r9.py
7297d1eec7101b5525f8bd6776b06a78079362df6c0943f3a17906ea7ab3ead3  backend/tests/test_phase6w_r1_1_acceptance.py
f1c850a09e538aa96447883641b1bdae1a71197152868dabe6e68527f7f6dec1  backend/tests/test_phase6w_r1_2_numeric_pipeline.py
ea257e0d72248165d3e5f5b861051f93fb7969b50c9f620daadc4cb2d45224ff  backend/tests/test_phase6w_r2_6_synthesis_optimization.py
46c61b91fa47c855dd83f651990e29af0b50d9f4a9d597c1af5866a70aa1a6fd  backend/tests/test_phase6w_r3_3_trace_durability.py
```

---
下一步：你需要操作

第一步：比对上述候选指纹。从仓库根目录运行以下命令重跑事实准入和发布回归。

```bash
backend/.venv/bin/python -m pytest -q backend/tests/test_chat_review_r8.py backend/tests/test_chat_review_r9.py
```

第二步：在同一候选的隔离环境中，以 `POST /api/v1/stock/600519/report-chat` 和 `POST /api/v1/chat/sessions/{session_id}/messages/stream` 测相同问题。依次问 2025 年半年报合并经营现金流净额、母公司经营现金流净额、基本 EPS 和稀释 EPS。展开证据核对原件页、行列与版本。再用隔离索引加入仿财报行，分别触发正常生成、模型超时、旧缓存回灌与 SSE 断线重连。检查正文、证据和回放中的合成金额均为零。

第三步：将第二步的问题、原件指纹、索引版本、模型版本、浏览器版本和并发参数保存为同一批次。负载基线可先用并发 1、4、8，每档分别记录冷、热缓存及实际成功样本数，测量 P50/P95、超时率、拒绝率和模型 token。记录测试环境的配额与超时设置。历史修订版本和东方财富观察时间分别取样核验，按复评结果确定放行范围。
