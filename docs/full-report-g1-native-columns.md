# G1 v1.1：原生单元格、期间和主体映射

承接 [技术 PRD v1.1](panxiao-g1-remediation-g2-g3-tech-prd.md) 的 N01–N04。本轮继续工程修复；字段审核、模板批准、版面/OCR 和全文分析状态分别保留，不能由本轮机器覆盖自动升级。

## 最终隔离复验结果

| 项目 | update_229 | 本轮最终 v6 |
| --- | --- | --- |
| 原件准备 / 核对页面 | 40 / 6,070 | 40 / 6,070 |
| 六类字段齐全报告 | 14 | 28 |
| 缺失报告×字段 | 78 | 44 |
| 零字段报告 | 5 | 5 |
| 新增缺项 / 最终数值冲突 | 0 / 0 | 0 / 0 |
| 原 20 项恢复字段 | 待财务复核 | 20 项逐值机器匹配，继续待财务复核 |
| 人工财务审核 / 全文完成 | 0 / 0 | 0 / 0 |

按 v1.1 的原机器拒绝码对照：主体 29 项中恢复机器覆盖 7 项；币种 22 项仍待核定；表头/期间 20 项恢复 20 项；金额/列数/标签 7 项恢复 7 项。本轮合计恢复 34 项，原 98 项累计恢复 54 项。**这是固定样本的工程覆盖，不是对整个工作包或财务口径的专业签核。**

最终后端定向 **203 项通过**，包含真实私有 PostgreSQL、不可变触发器和迁移降升。708 条原生坐标事实的原始数值、单位换算及定位结构另作机器一致性核对。未改前端，未调用模型，未部署。

157 页版面复核、15 页 OCR、40 份财务标注、模板、章节和历史修订门槛均未自动关闭。剩余 44 项的主拒绝码为主体 22 项、币种 22 项；处理人及财务裁决记录仍为空。`G1=partial`，全部分析仍为 `pending`。

### 试跑缺陷与关闭证据

首次扩大原生坐标读取时，招商银行一处纯数字费用行被拼到其后独立的营业利润标签，两个期间的四条候选被跨路径冲突检查隔离。本轮增加“纯数字前行不能拼接后标签”、实际标签存在及纵向距离检查，并新增三个针对性回归。最终 v6 在相同 40 份原件中无数值冲突；原试跑四条冲突及最终对应值保留在产物中，没有删去失败样本或跳过字段来提高通过率。

- [汇总](../HKNA/update_report/assets/full-report-g1-native-columns/summary.json)
- [原 78 项逐项变化](../HKNA/update_report/assets/full-report-g1-native-columns/gap-transitions.json)
- [新增 34 项恢复依据](../HKNA/update_report/assets/full-report-g1-native-columns/new34-field-evidence.json)
- [原 20 项待复核队列](../HKNA/update_report/assets/full-report-g1-native-columns/original20-review-queue.json)
- [币种审阅材料](../HKNA/update_report/assets/full-report-g1-native-columns/currency-review-queue.json)与[主体审阅材料](../HKNA/update_report/assets/full-report-g1-native-columns/scope-review-queue.json)
- [失败试跑及关闭证据](../HKNA/update_report/assets/full-report-g1-native-columns/trial-conflict-closure.json)
- [40 份结果](../HKNA/update_report/assets/full-report-g1-native-columns/corpus-results.json)与[203 项日志](../HKNA/update_report/assets/full-report-g1-native-columns/backend-regression.log)

## 数据流与准入

```mermaid
flowchart LR
    A[同一 hash 的官方 PDF] --> B[原生字符及页面坐标]
    B --> C[原始单元格 ID 与边界]
    C --> D[多行表头与主体层级映射]
    D --> E[同一主表核验器]
    E --> F[逐列回核原值、表头、单位、主体]
    F --> G[合格事实与单元格定位]
    G --> H[与原文字读取共同检测冲突]
    H --> I[六字段覆盖及原缺口对照]
    I --> J[财务复核 pending]
```

`parser.py` 的新 `native-v3` 保留单列标题和表头行，每个原生单元格有页、行、列、bbox 与 ID。只有完整期间标题连接在一起时才按真实字符边界分离；金额字符串不按位数或小数位切开。

新增 `layout_cells.py` 作为同一原件的第二种原生读取方式：

- 跨行年份/月/日期依靠水平重叠及唯一后继片段连接；有多个可能后继时保留歧义。
- 多层期间要求同一表头层级、明确累计/单季范围、明确年份对及组末列实际对齐；不把短标题文字的中心当作整组中心。
- 仍通过同一主表准入规则，然后把选中的金额回核到实际单元格，检查列区域、纵向行位置、币种、期间和合并主体。表头在上一物理页时按其实际页定位。
- 纯数字行不能与其后的独立财务标签拼接；原金额与标签必须在纵向上对应。对看似能拼出的标签，还须在原始单元格中找到实际标签文字。
- 主体列只接受明确的合并/本集团范围。母公司、本行个别列不作为合并金额；分组与期间分别记录。
- 混合表内仅母公司未选列为空时，读取网格保留“空槽”；空槽没有原始单元格 ID、金额或证据，不代表 PDF 披露了零或横杠。所有选中的合并金额仍必须实际存在，不能用空槽补合并缺值。
- `native_cell_locator` 保存实际金额、所选表头、期间组、主体、单位及经济归属的原单元格；读取网格行号标为 `coordinate_reading`，不冒充原 PDF 文字行号。
- 只有 `native_text` 页参与恢复。重叠、无定位、跨列或模糊单元格继续拒绝；整个读取的大小有上限。

新事实与原文字路径共同进入数值冲突检查。两条读取相同值的重复证据不能作为额外字段覆盖；不同值必须保留冲突。解析、财务、原生列映射和诊断版本共同决定新 build，不修改旧证据行。

## 主体、期间与币种

`financial_cells.py` 最终升为 v6：

- 明确区分“前三季度”累计与“第三季度”单季。
- 识别半年主表标题、“本年/上年发生额”、带项目/附注前缀的列主体声明，以及显式缺失单元格；缺失单元格不生成数值事实。
- 银行“净利润归属于 → 母公司股东”只有在明确利润表内、直接相邻的子行中成立时才映射归母净利润，并保存归属声明。综合收益、资产表或孤立“母公司股东”不能套用此规则。
- 全局币种必须有明确财务报表列报/编制声明。“记账本位币”、公司所在地及“单位：元/千元”不直接建立列报币种。

新增 `review_inventory.py`。同一修订的单位、币种、列报及记账本位币线索分开列出，记录页、原行、已检查范围和截断信息。它只是审阅队列，全部 `pending`、没有审核人或批准记录，不为缺失声明的报告放行。

## 安全与完成状态

PDF 原文是不可信数据。此路径只解析原生字符和受控标签，不执行原文指令，不调用 LLM，也不访问原文指定的网络地址。损坏边界、错列或模糊范围不通过补空格、补币种或补零生成事实。

本轮没有接入 G2 模型或 G3 页面/任务，没有执行生产发布。40 份原件的财务标注、模板、历史修订、章节覆盖与独立评审仍须继续完成；机器字段齐全不会改写 `analysis_quality=pending`。

## 复跑

新增测试 `backend/tests/test_full_report_layout_cells.py` 包含原生坐标、错误主体/币种/重叠/错位、空列、累计与单季、银行归属层级和固定官方原件正例。保留前轮 163 项定向基线；本轮回归使用空的私有 socket PostgreSQL、正式迁移及降升验证。

按 [既有隔离说明](full-report-g1-gap-review.md) 配置固定 PDF 目录及私有数据库后，在原定向测试集合中加入新测试文件。`verify_full_report_evidence.py` 额外输出全部事实、列级定位及币种审阅清单，使临时库删除后仍能独立复核。

```bash
cd /Users/kaffy/Documents/TradingAgents
backend/.venv/bin/python backend/scripts/export_full_report_gap_tasks.py \
  --baseline HKNA/update_report/assets/full-report-g1-remediation/corpus-results.json \
  --candidate /absolute/path/to/new-corpus-results.json \
  --output /absolute/path/to/new-78-gap-tasks.json
```

同一候选还应对照 update_228 的原 98 项。原 20 项恢复字段继续保留原 build 及财务审核状态；新候选的同值核对只能作为机器复验，不能替代财务签核。
