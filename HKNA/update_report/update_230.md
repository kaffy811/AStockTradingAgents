---
目前完成的工作汇总：

已完成

1. 原生单元格与列映射
- `backend/app/services/full_report/parser.py`、`contracts.py` 升为 native-v3，保留单列表头、单元格 ID 和原字符边界；连接的完整期间标题按实际字符位置分离，不按小数位切金额。
- 新增 `layout_cells.py`，保存原金额、表头、主体、单位、期间组和归属单元格；只有实际单元格、横向列和纵向行都匹配的值才准入。
- 多层累计/单季分别对应年份列；上一物理页的表头按原页读取。混合表只取合并/本集团列，母公司空列不生成金额或补零。

2. 主体、财务标签和币种审阅
- `financial_cells.py` 最终规则 v6，区分前三季度累计与第三季度单季；支持半年标题、本年/上年发生额、完整/换行的受控亏损说明和附注行。
- 银行净利润的“归属于→母公司股东”须为明确利润表下的直接子行，记录原归属依据；不从综合收益、孤立股东行或合并净利润推导归母值。
- 新增 `review_inventory.py`，分别整理同修订的单位、列报和记账本位币线索；全部待审，不自动授予财务批准。
- 版本参与不可变 build；旧目录不回填，原证据不覆盖。本轮无新增 migration。

3. 固定语料与回归
- 40 份官方原件、6,070 个物理页及页面文件最终复跑通过；原集合与 SHA-256 未改变。
- 六字段齐全报告 14→28；缺项 78→44；本轮恢复机器覆盖 34 项，新增缺项 0。原 98 项累计恢复机器覆盖 54 项，均不等于财务签核。
- 按原拒绝码：主体恢复 7/29、币种恢复 0/22、期间表头恢复 20/20、金额/列数/标签恢复 7/7；这不代表全市场同格式已通过专业验收。
- 剩余主拒绝码：主体 22、币种 22。五份零字段仍未关闭；157 页版面、15 页 OCR 未升级状态。
- 原 20 项逐值机器匹配；新 34 项附原事实和单元格依据；所有财务审核继续 pending。另核对 708 条原生坐标事实的原值、单位换算及定位结构。
- 最终后端定向 203 项通过，含真实私有 PostgreSQL、不可变触发器与 migration 降升；Python 编译通过。没有前端变更、真实模型调用或生产部署。

4. 扩大试跑时发现的缺陷已修复
- 首次试跑中，纯数字费用前行被拼到后面的营业利润标签，两个期间的四条候选产生冲突并被隔离。
- 加入禁止纯数字前行拼接后标签、实际标签匹配和纵向距离核验；新增三个回归。最终 v6 对同一 40 份原件无数值冲突。
- 原失败候选与最终关闭结果保留，未删除难样本或跳过冲突字段。该试跑结果从未作为 G1-V 或生产通过结论。

5. 交付记录
- [实施与复验](../../docs/full-report-g1-native-columns.md)。
- [汇总](assets/full-report-g1-native-columns/summary.json)、[原 78 项变化](assets/full-report-g1-native-columns/gap-transitions.json)、[新增 34 项原表依据](assets/full-report-g1-native-columns/new34-field-evidence.json)、[原 20 项待复核](assets/full-report-g1-native-columns/original20-review-queue.json)。
- [币种审阅](assets/full-report-g1-native-columns/currency-review-queue.json)、[主体审阅](assets/full-report-g1-native-columns/scope-review-queue.json)、[试跑冲突关闭](assets/full-report-g1-native-columns/trial-conflict-closure.json)。
- [40 份结果](assets/full-report-g1-native-columns/corpus-results.json)、[203 项测试](assets/full-report-g1-native-columns/backend-regression.log)、[迁移](assets/full-report-g1-native-columns/migration.log)、[最终源码指纹](assets/full-report-g1-native-columns/source-fingerprints.json)。

---
下一步：你需要操作

第一步：安排财务标注和独立复核，对原 20 项、新 34 项以及 44 个未决要求逐项填写审核人与证据。五份零字段原件不能凭“单位元/千元”或记账本位币补成人民币；银行普通股权益、全部归母权益及合并范围须分别核定。上述 JSON 是待审材料，不是财务签核数据库。

第二步：继续落实追加式审核记录及 reviewer/operator 权限，完成全部 40 份财务标注、模板批准、历史修订审计、章节归属和页面/OCR 处理。关键证据不足继续阻断；没有原文依据不得把 open 批量改成未披露或不适用。

第三步：单份通过 G1-V 后再启动该份 G2 真实分析。当前 G1 仍 partial，全文完成 0，模板仍 draft；本轮没有实施 G2/G3 或上线。

第四步：需要复跑时，按实施记录配置空的私有测试库及固定原件目录，运行新增测试及既有定向集合；使用新输出路径分别对照原 98 项和上一轮 78 项：

```bash
cd /Users/kaffy/Documents/TradingAgents
backend/.venv/bin/python backend/scripts/export_full_report_gap_tasks.py \
  --baseline HKNA/update_report/assets/full-report-g1-remediation/corpus-results.json \
  --candidate /absolute/path/to/new-corpus-results.json \
  --output /absolute/path/to/new-78-gap-tasks.json
```
