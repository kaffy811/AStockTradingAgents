---
目前完成的工作汇总：

已完成

1. **R10-01 · 续表和附注重置表格主体**
   - 表头标准化识别编号、空格及续表标记。遇到新的母公司表、无法确认主体的财务表或附注时，清除上一表的主体、期间、单位和列映射。歧义标题后的行内“合并口径”无法重新启用上张合并表的状态。明确的合并续表须提供本表期间与列。
   - 同页和跨页的母公司续表及歧义标题回归均阻断 888.88 元。实际主 Chat SSE 与快照构建路径也未收到该金额。 [主体识别](../../backend/app/services/report_fact_publication.py#L280) · [SSE 和快照回归](../../backend/tests/test_chat_review_r10.py#L67)

2. **R10-02 · 扣非基本 EPS 单独校验和发布**
   - 扣非基本、普通基本与稀释 EPS 使用不同指标。明确请求扣非稀释、缺少扣非单元格或无法核对期间和列时，返回证据不足。
   - 公司披露摘要采用单独口径。仅在报告明确列明主要财务指标、人民币、当期列及完整扣非基本 EPS 标签时接纳。贵州茅台 2025 年半年报扣非基本 EPS 为 **36.17 元/股**，来自第 5 页布局提取第 29 行第 1 列，标签接续至第 30 行。基本与稀释 EPS 均为 36.18 元/股，分别对应第 30 页第 24、25 行第 2 列。合并经营现金流量净额 13,119,061,031.33 元仍对应第 32 页第 28 行第 2 列。 [请求口径](../../backend/app/services/report_fact_publication.py#L168) · [披露单元格](../../backend/app/services/report_fact_publication.py#L338) · [半年报第 5 页](https://static.cninfo.com.cn/finalpage/2025-08-13/1224462930.PDF#page=5)

3. **R10-03 · 损坏的登记原件可从原始来源恢复**
   - 两个下载入口命中前均核验本地文件指纹和 PDF 结构。文件损坏、缺失或没有登记指纹时，通过既有 HTTPS 白名单重新获取。验证响应后，在同一目录原子替换文件，再提交登记。两个入口以同一报告行锁协调并发，隔离 PostgreSQL 验证并发时只发起一次下载。
   - 已登记指纹的恢复只接受相同版本。若同一 URL 的内容已被供应商替换，保留登记指纹并返回失败，由独立的历史版本流程核对。新响应无效或来源不可用时返回明确失败。两个入口均用正式巨潮地址实际恢复损坏文件，恢复后的 SHA-256 与已登记原件一致，Copilot 重新读出了现金流。该实测使用隔离文件和替代数据库。 [原件校验与替换](../../backend/app/services/report_pdf_storage.py#L24) · [真实库并发回归](../../backend/tests/test_chat_review_r10.py#L191)

```mermaid
flowchart TD
    A[登记原件] --> B[校验文件指纹和 PDF 结构]
    B -->|缺失或损坏| C[从允许的 HTTPS 地址重新获取]
    C --> D{内容有效且符合登记版本}
    D -->|通过| E[原子写入文件并提交登记]
    D -->|失败| F[返回恢复失败]
    B -->|通过| G[读取可信原件单元格]
    E --> G
    G --> H[校验表主体、指标、期间和单位]
    H -->|通过| I[生成事实 ID 和证据]
    H -->|证据不足| J[说明缺失]
```

4. **同一候选的验证**
   - 后端 58 个文件 **1,131 项通过、5 项环境用例默认跳过**。隔离 PostgreSQL 17.11 复跑 R7 至 R10 **92 项通过**，其中 5 项使用真实数据库。前端 8 个文件 **110 项通过**，生产构建和 Alembic 离线升降级通过，唯一迁移 head 为 `u9v0w1x2y3z4`。
   - 本地 Chrome 157.0.8103.38 使用生产构建、正式 PDF、实际 HTTP 与 SSE 处理路径。验证了独立问财报的证据展开、主 Chat 正文、缓存回灌、断线与重试。证据的页行列由 HTTP 响应核对。登录、数据库、检索和模型使用替代件，未验目标部署的完整链路。
   - 本地固定负载沿用第十轮的 8 次请求每档、同一正式原件与现金流问题。模型、检索、Redis 和数据库使用替代件。以下单位为秒，P95 取最近秩。 [第十轮复现与负载定义](../../docs/reviews/chatbot_review_2026-11-09_r10_reproductions.json)

| 并发 | 冷缓存 P50 / P95 | 热缓存 P50 / P95 | 成功数 |
|---:|---:|---:|---:|
| 1 | 0.37 / 0.43 | 0.37 / 0.40 | 16/16 |
| 4 | 1.51 / 1.63 | 1.52 / 1.60 | 16/16 |
| 8 | 3.19 / 3.23 | 3.09 / 3.15 | 16/16 |

   - 热缓存 24 次均命中，检索和模型调用为零，仍校验并解析当前原件。该数据仅供本机对照。目标环境模型 token、超时和拒绝率待测。
   - 本机 staging 服务未运行，真实模型验收所需独立 `DEEPSEEK_API_KEY_STAGING` 未配置。项目真实供应商开关维持关闭。目标部署、完整登录链、真实模型对抗、历史修订与东方财富报价观察时点待验。现阶段限于人工核对的个人研究。 [第十轮放行条件](../../docs/reviews/chatbot_review_2026-11-09_r10.md)
   - 工作树基线为 `release/demo-staging@e457475`。以下候选指纹覆盖本轮修改和上轮事实准入关键文件。

```text
ab1453943c985b29ba7eb4f2f5908337e3cce4a84ce89685dfb24a5c1a0d69ca  backend/app/agent/report_chat_cache.py
d1fa9078c66971bc272a947babd997ad67b89a234e48e83bbefa50d088a49e13  backend/app/agent/report_chat_copilot_agent.py
376277a70e45cc3cdc3f31b9af31b2da201617464519813d80b5b562e3714605  backend/app/services/company_v2_report_pdf_service.py
2c61105becf2602b6612b14a7e32d0ef2a83b27a3f1275b240fa1c430298757c  backend/app/services/report_fact_publication.py
0d42d66e2def4a96935ef38137208921048f43b9c88cda8ba65b17fe69713878  backend/app/services/report_pdf_download_service.py
bc87c4fe12e545275721b27435ef53199e2a1d55fe379a15d5b56d1aa290fc33  backend/app/services/report_pdf_storage.py
dffa7137836baa02a604688e8e1aa0dbb36c1c501fa58553e5a47211963e15e9  backend/app/services/verified_report_revision.py
3f386e5541e22f297b12c310dfa9fe224b41ad662f682d2bbcc96eeec149dee3  backend/tests/fundamental/test_phase6e_report_pdf_download_parse_ai.py
bdb45c8be76b6d6d299129b3552966f5c1725c8224403207f57135cfb5dba5c4  backend/tests/fundamental/test_phase6j_report_chat_copilot.py
b9cbb9df8063c102cb1c6364eabdbd59aaca6ef539a0880c60f02510c1c717fb  backend/tests/fundamental/test_phase6tc_pdf_download_parse.py
7cf08d08bbccbc44585cfbd38aaf475cc143114ba83961ed0b55ec438ee622aa  backend/tests/fundamental/test_phase6u_report_chain_alignment.py
4027c201b48550cbf20832f8e9231820f3559fdb68ce30d30f62f62cc811ae06  backend/tests/report_revision_fixtures.py
648eecdde73e6f0108128e915198ab5a756751857f9deea3227c0965d8f47db2  backend/tests/test_chat_r8_accuracy.py
a7ff9ff093684008b6245eac0dbbedac12279f6ef73ef32cc4be88f126436c67  backend/tests/test_chat_review_hardening.py
f3b8bd3225e9034255ad820d2f9669a3605c326ec6f791ff6916fc0c4d11f4ff  backend/tests/test_chat_review_r10.py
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

第一步：在仓库根目录核对候选指纹并运行定向回归。

```bash
backend/.venv/bin/python -m pytest -q backend/tests/test_chat_review_r9.py backend/tests/test_chat_review_r10.py
```

第二步：在目标隔离环境启用独立测试模型凭据并满足真实供应商的项目门槛。用 Chrome 和目标浏览器走完整登录链，在独立问财报与主 Chat 重测普通基本、稀释、扣非基本 EPS、母公司续表、恶意检索和未知 ID。复查正文、证据、回放、缓存回灌和断线重试。确认正式索引返回的页码与登记报告版本一致。

第三步：沿用并发 1、4、8 和冷、热缓存各 8 次的固定请求。保存候选指纹、部署配置与实测 P50/P95、超时、拒绝率及模型 token。历史报告版本和东方财富报价观察时点分别取样核验，再按目标环境结果判定放行范围。
