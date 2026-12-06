---
目前完成的工作汇总：

已完成

1. G1 字段诊断与原缺口对照
- 新增 `backend/app/services/full_report/diagnostics.py`，绑定不可变 build、revision 和 PDF 指纹，保存候选页/行、表头/单位/主体依据、拒绝阶段、已检查与排除页面。
- `preparation.py` 持久化诊断；诊断版本参与 build ID，旧 build 不原地改写。缺项处置保持 open，处理人和财务审核记录未填写。
- 新增 `backend/scripts/export_full_report_gap_tasks.py`，逐项保留原 98 项，同时暴露新增缺项；拒绝样本变更、原件哈希变化、重复字段、空事实覆盖和跨 build 诊断。

2. 主表解析与口径记录
- `financial_cells.py` 升为 v3，修复带行号的跨行标签、金额后换行的亏损说明、权益别名和标签内宽空格；支持受控的含字母附注编号。
- “资产合计”按总资产识别；“归属于母公司所有者权益（或股东权益）合计”与全部所有者权益分开。
- 每个字段的披露位置、合并主体、经济归属、所选列、期间与原行分别保存。
- 币种、混合主体、多层期间或粘连金额无法确认时继续拒绝；没有把记账本位币直接当列报币种，没有恢复旧问答目录来补数。

3. 固定语料与隔离回归
- 原固定 40 份官方 PDF 全部重新准备；6,070 个物理页及页面文件核对通过。
- 六类字段齐全由 4 份增至 14 份，缺项由 98 项减至 78 项，新增缺项 0；剩余 78 项均有候选位置及拒绝原因。20 项恢复字段附原表依据，仍待财务复核。
- 五份零字段报告仍未关闭；157 页需版面复核、15 页需 OCR。页面质量未因字段恢复而自动升级。
- 最终后端定向 163 项通过，包含真实私有 PostgreSQL、不可变触发器及迁移往返；Python 编译通过。未跑前端或全量后端，未调用模型，未部署。
- G1 仍部分通过；财务审核通过 0、全文完成 0、模板仍 draft；没有新增 G2/G3 功能。

4. 文档与可复核产物
- 实施记录：[`docs/full-report-g1-remediation-implementation.md`](../../docs/full-report-g1-remediation-implementation.md)。
- [汇总](assets/full-report-g1-remediation/summary.json)、[原 98 项任务](assets/full-report-g1-remediation/gap-tasks.json)、[恢复字段原表依据](assets/full-report-g1-remediation/restored-field-evidence.json)、[零字段诊断](assets/full-report-g1-remediation/zero-report-diagnostics.json)。
- [40 份结果](assets/full-report-g1-remediation/corpus-results.json)、[回归日志](assets/full-report-g1-remediation/backend-regression.log)、[迁移日志](assets/full-report-g1-remediation/migration.log)、[源码指纹](assets/full-report-g1-remediation/source-fingerprints.json)。

---
下一步：你需要操作

第一步：安排财务标注人与独立复核人读取上述缺口队列及恢复字段依据，先核对五份零字段原件的列报币种、期间与主体。不能仅把 open 改成“未披露”，也不能把 coverage_restored 当签核通过。

第二步：继续修复剩余 78 项。机器诊断的主因分布为主体不明 29、币种未确认 22、表头未确认 15、期间列歧义 5、金额对齐 4、列数不符 2、标签未识别 1。需以版面单元格处理多层表头和数字粘连，逐项核对汇总表、附注与主表；这些是机器拒绝原因，不代表已完成专业根因裁决。

第三步：完成全部页面/章节质量、原件历史修订审计、公式勾稽、40 份财务标注与模板批准，再进行 G1-V 独立验收。依照 PRD，单份 G1-V 合格后才能进入该份报告的 G2 真实分析；本轮不具备上线或“全文分析完成”条件。

复跑命令和私有测试库要求见实施记录；对照原缺口可执行：

```bash
cd /Users/kaffy/Documents/TradingAgents
backend/.venv/bin/python backend/scripts/export_full_report_gap_tasks.py \
  --baseline HKNA/update_report/assets/full-report-g1-gap-review/corpus-results.json \
  --candidate /absolute/path/to/new-corpus-results.json \
  --output /absolute/path/to/new-gap-tasks.json
```
