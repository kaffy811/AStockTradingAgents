# 盘晓全文财报分析 G0/G1 开发与验收

本轮只建设定义与样本、原件修订和全文证据准备。输出 `quality_status=pending`，业务解释、跨章综合、持久分析任务和前端报告属于后续 G2/G3。

## 调用与数据流

```mermaid
flowchart LR
  A[已登记正式报告与信息截止时间] --> B[校验证券、报告类型与披露日期]
  B --> C[独立进程核验原件哈希及报告身份]
  C --> D[登记全部物理页、文字块、图片与表格候选]
  D --> E[章节树、主表单元格与币种单位证据]
  E --> F[不可变修订、页面文件与数据库索引]
  F --> G[待章节分析与财务复核]
```

代码入口为 `backend/scripts/prepare_full_report_evidence.py`。它在独立解析子进程中处理全文，调用期间释放报告查询的数据库连接。父进程以短事务提交不可变记录。解析子进程不能调用模型、访问任意网址或执行 PDF 中的指令。

## 已实现的契约

- `full_report/contracts.py` 从实际页面清单、模块要求项和已核验声明目录计算覆盖。重复页、缺页、扫描未处理、未知章节、缺少 M10、未解决冲突及独立评审未通过都会阻止 complete。
- 通用企业与银行采用不同的版本化要求项。当前模板处于 draft，适用性和重要性还需财务评审。季度报告缺少年报级披露时保留待判断项。
- 原件修订绑定证券、报告类型、报告期、披露日期和哈希。原件归档与逐页文件保存在现有报告持久卷的 `.report-evidence` 和 `.full-report` 子目录。G1 记录历史修订披露关系待复核，不据此宣称 point-in-time 验收通过。
- 原生解析登记每个物理页、尺寸、旋转、文字块坐标、图片、表格候选单元格坐标和章节树。候选行列没有经过口径校验时保持 candidate。印刷页码尚未可靠识别时保存空值。
- 保留四类状态差异。无可读文字是 `ocr_required`，大面积图片或版面未恢复是 `layout_review_required`，异常页是 `parse_failed`，空内容流才是 blank。全书平均字符数不作为成功依据。
- 已核验的指标与候选表格分别存储。全文主表支持明确的本期/上期年度列，保留附注中的人民币列报声明、单位行和合并表标题。营业总收入、营业收入、合并净利润和归母净利润使用独立指标。
- 公式注册包含归母利润率、经营现金与归母利润比、相邻季度累计经营现金差分。要求同证券、同原件、合并口径、单位和期间匹配，分母不为正时拒算。不允许用 EPS 或 ROE 差分代替单季值，银行不套用工业现金质量公式。
- PostgreSQL migration 为 `z4a5b6c7d8e9`。四张证据表通过触发器拒绝更新与删除，重跑采用版本键和内容 hash。页面文件丢失或校验失败会拒绝复用。

解析资源限制为每份 80 MiB、1000 页、单页 8 秒、总墙钟 300 秒、CPU 240 秒。Linux 子进程另外限制 2 GiB 地址空间。达到限制会返回失败或明确缺页，不能截断后宣称全文成功。这些是当前开发限制，目标环境仍需验证容量、吞吐、内存与备份恢复。

## 重复执行

先在隔离 PostgreSQL 中执行正式迁移，再对已登记的报告运行准备命令。

```bash
cd /Users/kaffy/Documents/TradingAgents/backend
DATABASE_URL="${FULL_REPORT_TEST_DATABASE_URL:?需先设置隔离数据库地址}" \
  .venv/bin/python -m alembic upgrade head
DATABASE_URL="${FULL_REPORT_TEST_DATABASE_URL:?需先设置隔离数据库地址}" \
REPORT_PDF_DIR="${FULL_REPORT_TEST_PDF_DIR:?需先设置隔离原件目录}" \
PYTHONPATH=. .venv/bin/python scripts/prepare_full_report_evidence.py \
  --report-id <已登记报告ID> --ts-code 300750.SZ --template non_financial
```

40 份固定原件目录位于 `backend/tests/fixtures/full_report_sample_plan.json`，包含原件地址、披露日期、哈希、页数及人工标注状态。采集目录为24份非金融企业、16份银行，包含15份年报及18份超过200页的原件。四个原计划项未找到可确认的完整正文，已通过 `replaces_sample_id` 留存替换关系。来源可复取不代表数值和风险标注已通过。

```bash
cd /Users/kaffy/Documents/TradingAgents/backend
PYTHONPATH=. .venv/bin/python scripts/collect_full_report_samples.py \
  --reuse-sources --download-dir /private/tmp/full-report-golden \
  --output /private/tmp/full-report-catalog-new.json
```

独立语料验收程序只接受在私有 Unix socket 目录运行的全新 PostgreSQL。`FULL_REPORT_TEST_DATABASE_URL` 应指向该隔离库，`REPORT_PDF_DIR` 应指向临时目录。程序不删除已有数据库记录。

```bash
cd /Users/kaffy/Documents/TradingAgents
PYTHONPATH=backend backend/.venv/bin/python backend/scripts/verify_full_report_evidence.py \
  --pdf-dir /private/tmp/full-report-golden --output /private/tmp/full-report-g1-results.json
PYTHONPATH=backend backend/.venv/bin/python -m pytest -q backend/tests/test_full_report_foundation.py
```

## 待验收项目

40份样本仍需完成财务人工标注、挑战集标签复核及重点主表和附注的定位正确率评审。不能因页面已经登记，或获得若干已核验单元格，就认定 G1 的全部财务内容已经验收。OCR、复杂版面、未知表头、无法确认币种或范围的候选继续进入复核清单。

G2 需补齐声明级证据支持、经营解释、反证和跨章分析。G3 需完成持久任务、预算、取消恢复、鉴权 API、前端与真实模型闭环。G1 不调用 Gemini，也不产生对外可读的全文分析报告。


## G1 增量修复与更严格的字段覆盖

首轮发现的身份、乱码、期间列和原件指纹问题，见后续 [G1 缺口修复与隔离复验](full-report-g1-gap-review.md)。新链将原件指纹与页面指纹分开，启用修订契约 v2；复用前同时核对归档原件和页面文件。历史不可变记录不原地覆盖。

关键字段采用六类本期合并口径的逐项门槛，不能因为字段目录非空就视为齐全。G1 已核验目录不直接导入旧问答事实；旧链的多年汇总与请求期间语义需要重新按全文契约核验。模板财务人工审核、完整附注及 G2/G3 仍须单独验收，所有准备产物继续保持 pending。
