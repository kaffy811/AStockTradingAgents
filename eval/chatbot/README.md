# Chatbot 阶段 1：离线评测基线

本目录只增加评测、夹具、报告和评分入口。未修改聊天业务实现、`ai_engine_v2`、对外 API、生产配置或供应商接入。本阶段交付后停止，阶段 2 需用户确认。

## 先读什么

- `reports/baseline_v1/baseline.md`：最终基线、四个原始失败、覆盖矩阵及解释边界。
- `reports/baseline_v1/baseline_current_failures.json`、`baseline_v2_failures.json`：逐案失败检查项。
- `cases.jsonl`：345 条带标准标签的用例；300 条基础题、25 组连续对话、20 条边界题。
- `reports/manual_review_30.md`：30 条实际回答，等待人工评分。
- `reports/source_inventory.md`：PB 定义、银行指标字段和申万银行指数核验结论。
- `reports/worktree_distribution.md`、`reports/freeze_summary.json`：原有 916 条改动的分布和获准冻结的范围。

## 基线绑定

固定业务状态是 **`6cc2b97c49df5965aed99878bd70f7c5b4949446dbabbb0d866b5123317fd692`**。

它包含原来已跟踪及未跟踪的业务代码、配置示例、测试、必要夹具；基点提交为 `dd710152fd40`，**不能仅凭这个提交复现原工作区**。未跟踪的 v2 代码也已复制进冻结源。原有删除状态保留，没有恢复 `data/stock_master/hk_stocks.csv`。

本机源副本在 `.state/6cc2b97c49df5965/source/`，3,575 个文件、36,931,227 字节。相邻 `manifest.json` 保存逐文件摘要；`excluded_artifacts.json` 只登记 10,939 个大型附件/交付物的路径、大小和摘要，未复制其内容。`.state/` 不进入 Git；移动机器时须另行安全移交这份获准副本和清单。不能把未来工作区重新冻结后继续叫同一个基线。

清单文本另保存在 `reports/source_manifest.json`、`reports/excluded_artifacts.json` 随评测提交；这些是路径和摘要，不包含附件正文。已逐文件复查原业务源，摘要与冻结源一致；原有状态记录仍为 916 条。

运行前逐文件校验源摘要；报告另绑定用例、主数据夹具、业务口径和评测框架摘要。默认最终结果在 `reports/baseline_v1/`。绑定变化会拒绝覆盖旧全量报告；新实验须使用新的 `--output` 路径并说明变更原因。`reports/final/` 和根目录旧预跑结果不是交付基线。

`freeze.py` 是这次获准冻结的辅助程序，已有 `.state/active.json` 时拒绝再建。**日常复跑不要运行它，也不要删除 active 指针来绕过保护。** 新克隆若没有获准源副本，应先恢复副本，而不是把新 HEAD 当旧基线。

## 一键运行

在项目根目录使用现有 `backend/.venv`（Python 3.10+，本次环境已安装业务依赖、pytest、pandas、AKShare），同时需要 Node.js 执行冻结前端的文本清理函数；不安装新依赖，不需要真实 `.env`、账号或令牌。

```bash
PYTHONDONTWRITEBYTECODE=1 backend/.venv/bin/python eval/chatbot/run.py --candidate current
PYTHONDONTWRITEBYTECODE=1 backend/.venv/bin/python eval/chatbot/run.py --candidate v2
PYTHONDONTWRITEBYTECODE=1 backend/.venv/bin/python -m pytest eval/chatbot/test_framework.py -q -p no:cacheprovider
```

单案调试：

```bash
PYTHONDONTWRITEBYTECODE=1 backend/.venv/bin/python eval/chatbot/run.py --candidate current --case S003 --output reports/debug
```

`run.py` 返回 0 表示评测流程完成，**不表示产品通过验收**。检查报告中的失败项、执行范围和分母。业务未改、绑定相同时可复跑；随机请求 ID、事件 ID 和运行耗时会变化，不能用整份 JSON 字节完全相同作为复现标准。

## 两个适配器实际测到了什么

| 候选 | 真实执行 | 被替换/未覆盖 |
|---|---|---|
| current | 冻结 `process_message`、原路由、实体解析、原工具、模板、上下文消解和记忆更新、前端文本清理 | 外部取数替换为合成 I/O；内存模拟 SQL 存储边界；没有 HTTP、登录、真实 PG、浏览器卡片或模型答案 |
| v2 | 冻结 L1 路由、已有 `local_responses`，上下文仅使用其输出 | 未绑定完整 PG/runtime/已准入行情发布链路，不能冒充完整 v2 行情与财务评测 |

v2 345 条都有路由结果，141 条本地回答实际执行；202 条需要完整 runtime，另 2 条是既有本地交付器拒绝既有计划，均单独登记。204 条未执行回答不记为模型空答，也不记通过。没有为了接入而改动 v2。

两者使用同一问题集和合成证券主数据，但执行范围不同，不能用全量回答指标直接比较优劣。未来补齐 v2 所需隔离 PostgreSQL/`ai_v2` schema、owner/session、准入快照与发布适配器后，需要另建完整基线。

适配器只收到问题、夹具类型和真实连续对话，不收到标准实体、预期意图或要点；不会把标准答案灌回下一轮。25 组多轮用例按末轮评分，所有中间输入、输出与候选记忆均保留供复查。

安全覆盖配置明确为：关闭模型、关闭 PDF 问答、`agent_executor_mode=legacy`、禁用共享真实采集。全部价格/财务/新闻是合成测试值，**不是股票真实数据**。本次 current 的 18 次模型请求尝试及 4 次未替代的外部 I/O 尝试被阻断；不是“没有任何调用尝试”。v2 无这些尝试。供应商与付费模型均未实际调用。此结果不代表生产实时表现或服务 SLA。

## 标签与断言

每条包括 `case_id`、`expected_task`、`expected_scope`、`expected_entities`、`expected_decision`、`expected_tools`、`forbidden_tools`、`required_points`、`forbidden_content`、夹具、状态和标签。指标题额外给出 `target_metric`，部分案例给出窗口和内部观测要求。

十类任务：`concept_edu / metric_lookup / stock_overview / screen_compare / doc_qa / calc_backtest / decision_support / macro_market / platform_help / chitchat`；五类范围：`none / single_stock / multi_stock / sector / market`。覆盖实际出现的组合，不宣称 50 个笛卡尔组合均已验证；空格见覆盖矩阵。

适配映射只读取候选已输出的 route、handler、plan 和实体。已有 `_handle_compare` 计为比较，`official_report_pdf_direct` 计为文档任务；粗粒度 `stock_eod_research` 只能计为 overview，不能因为题目在问 PB 就补出 metric 意图。未知 fallback 保留未分类。因此准确率是**对新目标契约的严格符合率**，不等于线上用户理解率的无偏估计。

| 指标 | 定义及边界 |
|---|---|
| 任务/范围/联合准确率 | 各自标准标签匹配；联合需两个都对；分母为实际执行路由的用例 |
| 实体链接准确率 | 显式/继承实体集合完全匹配；歧义题不得擅自确定对象；分母为应验证实体的 199 条 |
| 数字有出处率 | 逐金融数值匹配候选实际证据记录的值、单位、已知指标、对象、时点及出处；不是与夹具里任意同值数匹配 |
| 空答率 | 已执行且合成数据可回答的限定子集，完全不含所需语义要点视为空答；本轮不把未提供全市场投影的 macro/screen 或 v2 未执行题算进分母 |
| 术语泄露率 | 实际文本包含已列内部词的比例；词表不证明覆盖所有潜在泄露 |
| 要点完整率 | 全部必要正则要点均满足；仅为离线代理，不能替代人工语义判断 |

数值规则识别单位、Unicode 数字、中文数词、无单位金融数；排除日期、代码、窗口等元数据，0/0 显示 N/A。它不是通用语义证明器，未来需增强复合语句、公式假设和多实体数值绑定。当前 97.26% **未达到阶段 5 的 99%**。无金融数的 v2 不能记成 100%。E15 所需“偏差日志已产生”尚无可观察证据，保守失败，不能据此宣称验证了日志机制。

窗口断言核对实际工具入参（21 个价格端点、720 小时新闻）。单指标题检查不应套多节报告或显示“暂缺”；全失败需简短。报告列每个检查失败，并保留原答案；没有删除失败用例来提高成绩。

## 已定业务口径

- PB 优先供应商，缺失按收盘价/最近已披露每股归母净资产复算并标注；两值并存时后台比对，偏差超过 3% 只记日志。相对偏差分母尚待阶段 4 前确认，不在此擅自定案。
- 官方供应商 PB 定义和 bps 定义见 `reports/source_inventory.md`。没有分母报告期证明时，不能贴 MRQ/LF；PB 不标 TTM。当前来源尚不能完整提供所要求映射，测试不会伪造这些元数据。
- 申万银行指数没有已接通的 `sw_daily` 路径及账号权限凭证。本轮只读核验，实际权限**未验证**，不能归因于权限不足；暂按 C，明确不做行业收益比较，不使用等权样本。
- 近况默认 20 个交易日价格、21 根 K 线，新闻 30 个自然日；显式时间优先。
- 银行指标用最新已披露合并报告期；净息差为披露累计年化值，不良率/拨备覆盖率为期末值；不推单季、不偷换字段。当前这些数据未贯通，因此断言暴露缺口。

这些是评测预期，不是本阶段已经完成的业务实现。

## 人工与未来 Judge

`prepare_review.py` 导出 30 条包含四个原始案例、全部任务类型和多轮/边界题的材料。JSONL 的 `score`、`reviewer` 仍为空。评分规则：1 未回答；2 只沾边；3 有部分帮助但缺关键点；4 切题且覆盖主要诉求；5 清楚、完整、有必要反例及核对办法。只评价切题、完整、易懂；数值真值由规则判断，不能让 Judge 推翻数值检查。

目前 **没有执行 LLM Judge，也没有选择收费模型**。执行前须告知模型、输入/输出 token 预算、预估费用并取得用户批准。评分材料不是模型自动生成分数。

将人工分数填入模板副本后，可与未来获准且独立评分的 Judge 文件比较：

```bash
PYTHONDONTWRITEBYTECODE=1 backend/.venv/bin/python eval/chatbot/score_agreement.py --manual eval/chatbot/reports/manual_scores.completed.jsonl --judge /absolute/path/judge_scores.completed.jsonl
```

主一致率预先定义为双方是否同判“有用”（分数 ≥4）；另报原始 1–5 分完全一致率和相差一分内比例。至少 30 个真实配对才判断是否达 80%，不以空模板或测试中的模拟分数充当结果。当前配对 0，一致率 N/A。

## 后续回归入口

`compare.py --baseline <旧报告> --candidate <新报告>` 仅比较同用例/夹具/业务口径/框架/配置/执行范围的报告；拒绝把 current 全流程代理与 v2 组件硬比。数据分母变化需检查 `not_comparable`，不能用执行更少题目声称空答下降。出现回退时返回非零，必须先解释再继续；新框架或业务口径须单独建立基线，不能冒充业务提升。

目前只建立基线，**不批准上线**。下一阶段建议先做 L0 的任务×范围、显式切换清空旧实体，以及投教与文档能力分离；用户确认后才开始阶段 2。
