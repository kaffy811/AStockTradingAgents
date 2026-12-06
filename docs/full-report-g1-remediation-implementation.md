# G1 缺项诊断与主表解析修复记录

本轮对应 [G1/G2/G3 PRD](panxiao-g1-remediation-g2-g3-tech-prd.md) 的 D1：实现 R01 的机器诊断与对照导出，修复 R03 的部分跨行标签/附注识别，并补充 R06 的主体、归属与披露位置记录。其余工程缺口及财务审批仍须继续验收。

## 本轮隔离复验结果

| 项目 | 原基线 | 本轮 |
| --- | --- | --- |
| 原件准备 | 40/40 | 40/40 |
| 已核对物理页面文件 | 6,070 | 6,070 |
| 六类字段齐全报告 | 4 | 14 |
| 六类字段存在缺项的报告 | 36 | 26 |
| 缺失报告×字段 | 98 | 78 |
| 零字段报告 | 5 | 5 |
| 新增缺项 | — | 0 |
| 人工财务审核 / 全文完成 | 0 / 0 | 0 / 0 |

原 98 项逐项保留：20 项恢复机器字段覆盖，另外 78 项均有候选页/原行和拒绝原因。恢复项另存事实、期间、原值、单位、主体和列级来源；**恢复字段覆盖仍待财务复核**。尚有 157 页 `layout_review_required`、15 页 `ocr_required`。不能以所有原件准备成功宣称 G1-V 通过。

本轮最终后端定向 **163 项通过**，包含私有 socket PostgreSQL、证据不可变触发器和 migration 降升往返；不是全量后端或生产验收。未改前端，未调用 Gemini，未部署。

- [统计与源码指纹](../HKNA/update_report/assets/full-report-g1-remediation/summary.json)
- [原 98 项缺口队列](../HKNA/update_report/assets/full-report-g1-remediation/gap-tasks.json)
- [20 项恢复字段原表依据](../HKNA/update_report/assets/full-report-g1-remediation/restored-field-evidence.json)
- [五份零字段逐项诊断](../HKNA/update_report/assets/full-report-g1-remediation/zero-report-diagnostics.json)
- [40 份完整复跑结果](../HKNA/update_report/assets/full-report-g1-remediation/corpus-results.json)
- [163 项回归日志](../HKNA/update_report/assets/full-report-g1-remediation/backend-regression.log)

## 实现边界

```mermaid
flowchart LR
  A[固定原件、修订和全部页面] --> B[主表逐列核验]
  B --> C[合格事实及原页依据]
  B --> D[拒绝阶段和候选原行]
  C --> E[六类本期合并字段检查]
  D --> F[缺项诊断]
  E --> F
  F --> G[对照原 98 项缺口的处理队列]
  G --> H[财务标注、独立复核和模板审批待完成]
```

- `financial_cells.py` 升为 `full-statement-cells-v3`。带行号的跨行标签、金额后换行的亏损说明和权益标签，只有拼接后准确命中受控别名才准入；标签中的行号不作为金额。标签内宽空格不再被直接当成附注列。
- 支持“资产合计”以及完整的“归属于母公司所有者权益（或股东权益）合计”；不以股东权益合计替代归母权益。附注 `四(65)(h)` 可作为附注识别，任意说明文本仍被拒绝。
- 数值证据分别记录 `disclosure_location`、`consolidation_scope`、`economic_attribution`、所选列、实际期间及原行。现有 `ReportFact.scope` 的合并口径保持显式核验。
- `diagnostics.py` 为每个缺项记录 build/revision/PDF hash、候选页/行、表头、单位和主体依据、失败阶段、已检查页及排除页。没有候选时保留检查范围；不会自动判为“未披露”。复杂版面的块/单元格精确对应仍需后续实现和复核。
- 缺项的处置只能为 `open`；处理人和审核记录为空。代码不自动作财务签核，也不创建“未披露/不适用”裁决。
- 诊断规则版本参与 build ID；旧 build 不会被原地改写或直接复用。诊断写入现有不可变 manifest，无新增迁移。
- `export_full_report_gap_tasks.py` 保留原固定集合与原件 hash，对照原缺口，同时单列新增缺口。字段恢复仅标 `coverage_restored`，财务状态仍为 `pending`；重复样本、字段、空事实“covered”和跨 build 诊断会被拒绝。

## 安全与发布状态

PDF 文本仍是不可信输入。本轮不执行原文指令，不调用模型，不接收任意网络地址；别名放宽仅用于诊断时不会生成事实。正文发布仍须经过原件、期间、单位和主体核验。

单位“元/千元”、A 股身份及记账本位币，均不自行补成经过核验的列报币种。数值粘连、混合列主体无法确认、多层期间不明确等问题继续阻断，不能仅为提高字段覆盖率猜测。

本轮没有新增 G2/G3 生成、任务或用户页面。全文状态继续 `pending`，模板仍为 draft，人工审核通过数为 0，生产未部署。

## 复跑

在空的私有隔离 PostgreSQL 中先执行正式迁移，再按 [语料验收说明](full-report-g1-gap-review.md) 运行定向测试及固定语料准备。原件目录必须是固定 SHA-256 的 40 份官方 PDF。本轮新增测试文件为 `backend/tests/test_full_report_remediation.py`。

语料程序 `backend/scripts/verify_full_report_evidence.py` 现在输出 build/revision、逐项诊断、逐页质量统计及质量缺口。对照导出：

```bash
cd /Users/kaffy/Documents/TradingAgents
backend/.venv/bin/python backend/scripts/export_full_report_gap_tasks.py \
  --baseline HKNA/update_report/assets/full-report-g1-gap-review/corpus-results.json \
  --candidate /absolute/path/to/new-corpus-results.json \
  --output /absolute/path/to/new-gap-tasks.json
```

输出文件必须使用新路径，避免覆盖旧复验产物。所有原有缺项均保留，新增缺项不能藏在原 98 项统计之外。

## 继续验收

1. 对币种未确认的原件提供同一修订的明确列报依据或经财务审批的规则；先完成五份零字段原件的原表审核。
2. 针对多层/换行期间、并列表主体及数字粘连，通过版面单元格建立映射，补充正反用例。汇总表仍需新列级契约独立核验。
3. 完成全部非原生可读页分类与恢复、章节归属、历史修订审计、公式勾稽、40 份财务标注及模板审批；处理人和复核结论通过独立审核记录保存。
4. G1-V 合格后，按 PRD 启动该份报告的 G2；不能将机器覆盖齐全等同于 G1-V 或全文完成。
