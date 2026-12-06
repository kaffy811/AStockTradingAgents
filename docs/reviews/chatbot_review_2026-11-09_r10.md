# TradingAgents Chatbot 第十轮验收

2026-11-09 · `release/demo-staging` · 工作树基线 `e457475a99acd7c6d475d27abb379854fc741206`。开发报告所列 20 个文件指纹均匹配。验收范围是 R9 三项修复、正式原件、隔离数据库及本地运行，放行判定沿用第五轮约定。 [开发与验证记录](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/update_193.md) · [第九轮复评](/Users/kaffy/Documents/TradingAgents/docs/reviews/chatbot_review_2026-11-08_r9.md) · [放行关口](/Users/kaffy/Documents/TradingAgents/docs/reviews/chatbot_review_2026-11-07_r5.md:182)

## 1. 执行摘要

原三项回归通过，官方半年报的现金流与两种 EPS 正例通过。第十轮未通过对外放行。补测复现 1 项 P0 和 2 项 P1，带编号的母公司续表可被标为合并，扣非 EPS 请求会得到基本 EPS，损坏的已登记 PDF 无法通过现有入口重下。真实目标环境和历史版本证据仍有缺项，当前限于人工核对的个人研究。

## 2. 调用链与既有问题复验

```text
问财报 / 主 Chat → 确认证券与报告期 → 检索页码线索
  → 读取登记 PDF、验证指纹与封面 → 解析表格主体与单元格（R10-01）
  → 匹配所问指标（R10-02）→ 生成事实 ID → 模型或缓存选择 ID
  → 确定性正文、引用及快照 → API 或事务提交后的 SSE
原件恢复 → 两个下载服务的本地命中判断（R10-03）
```

| R9 原问题 | 独立复验 |
|---|---|
| 仿财报行取得事实 ID | 原检索、超时和缓存反例通过。正式原件正例中，检索替身只提供页码，仿造数值未发布。 [原件与缓存回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r9.py:114) |
| 母公司表被错标为合并 | 原空格和断行反例通过。编号续表及无括号续表仍可继承合并状态，见 R10-01。 [表头回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r9.py:209) |
| 稀释 EPS 被基本 EPS 替代 | 原反例通过。正式原件两项均为 36.18 元/股，证据来自同页不同单元格。扣非基本 EPS 仍有独立反例。 [EPS 回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r9.py:255) · [正式半年报](https://static.cninfo.com.cn/finalpage/2025-08-13/1224462930.PDF) |

用与开发报告相同 SHA-256 的贵州茅台 2025 年半年报，配合固定数据库、检索页码和模型选择器运行真实 Copilot。合并现金流为 13,119,061,031.33 元，基本与稀释 EPS 均为 36.18 元/股。对照正式披露，三条正例均匹配。独立复跑的 R7 至 R9 套件包含真实并发与回放用例。 [正式半年报](https://static.cninfo.com.cn/finalpage/2025-08-13/1224462930.PDF) · [真实回放用例](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r8.py:268)

## 3. 第十轮阻断项

| # | 严重度 | 维度 | 位置 | 事实与推断 | 影响 | 修复 |
|---|---|---|---|---|---|---|
| R10-01 | P0 | A/B | `_heading_scope`、`collect_report_facts` | 【事实】编号或无括号的母公司续表在合成已登记 PDF 中被解析为合并事实。【推断】有相同布局的真实原件可能发生主体错配 | 错主体的金额、ID 和引用均可发布 | 遇财务表标题族先重置表状态，再解析主体及续表标记。标题有歧义时跳过 |
| R10-02 | P1 | B | `requested_metrics` | 【事实】在正式原件询问扣非基本 EPS 时，返回普通基本 EPS 且标记完成 | 正文标签写明基本 EPS，仍未满足所问口径 | 将扣非基本 EPS 单独建模，无法可靠提取时返回证据不足 |
| R10-03 | P1 | C/D | `ReportPdfDownloadService.download`、`CompanyV2ReportPdfService.download_report` | 【事实】本地登记文件被替换后，两个入口均返回已有文件，网络零调用。Copilot 随后拒绝读该文件 | 损坏文件反复命中下载缓存，常规入口无法恢复 | 验证本地字节与登记指纹再返回成功。失配时从允许 HTTPS 来源重下并原子登记 |

### 证据定位与复现

**R10-01 · 母公司续表仍可继承合并主体。** 合成一份带匹配封面和登记指纹的可搜索 PDF。在合并表之后放入 `母公司现金流量表（续表1）` 或 `母公司现金流量表 续`，以及母公司金额 888.88 元。真实 Copilot 输出 888.88 元，标签为“合并累计”，状态 `completed`、`valid=True`。只改为 `母公司现金流量表（续表）` 时安全返回缺失。复现说明表状态的变体覆盖，未观察到正式样本含该错误布局。 [标题识别](/Users/kaffy/Documents/TradingAgents/backend/app/services/report_fact_publication.py:248) · [状态切换](/Users/kaffy/Documents/TradingAgents/backend/app/services/report_fact_publication.py:335) · [财务行读取](/Users/kaffy/Documents/TradingAgents/backend/app/services/report_fact_publication.py:358)

```python
compact = re.sub(r"[\s\u200b-\u200d\ufeff]+", "", text).strip("|#*:")
compact = re.sub(r"^(?:\(?[一二三四五六七八九十\d]+\)|[一二三四五六七八九十\d]+[、.])", "", compact)
compact = re.sub(r"\((?:续|续表)\)$", "", compact)
table = r"现金流量表|利润表|资产负债表|所有者权益变动表|财务报表|财务报告|口径"
if re.fullmatch(rf"母公司(?:个别|单体|\((?:个别|单体)\))?(?:(?:{table})(?:附注)?)?", compact):
```

```python
for row_index, (line_index, raw_row) in enumerate(rows, 1):
    row = raw_row.strip()
    indent = len(raw_row) - len(raw_row.lstrip())
    if (scope := _heading_scope(row)) is not None:
        state = _TableState(scope=scope)
```

**R10-02 · 扣非基本 EPS 请求得到普通基本 EPS。** 在正式半年报上问“2025年半年报扣除非经常性损益后的基本每股收益是多少”。实际 Copilot 返回 36.18 元/股，标为基本 EPS，状态为 `completed`。正式半年报的扣非基本 EPS 为 36.17 元/股。请求解析只对 ROE 和归母净利润应用扣非约束。 [请求口径映射](/Users/kaffy/Documents/TradingAgents/backend/app/services/report_fact_publication.py:151) · [正式半年报第 5 页](https://static.cninfo.com.cn/finalpage/2025-08-13/1224462930.PDF#page=5)

```python
if "扣非" in question or "扣除非经常性损益" in question:
    if "roe" in result:
        result.remove("roe")
        result.add("deducted_roe")
    if "deducted_parent_net_profit" in result:
```

**R10-03 · 损坏 PDF 无法通过现有下载入口恢复。** 在临时目录替换已登记 PDF 的字节并保持原指纹及 `downloaded` 状态。报告下载入口返回 `exists`，Company V2 下载入口返回 `ok=True`、`downloaded`。替代 HTTP 客户端调用为零，数据库无提交，随后真实 Copilot 拒绝该 PDF。常规已下载判断只检查路径存在。重新下载的重复文件判断也需核对磁盘字节。 [报告下载](/Users/kaffy/Documents/TradingAgents/backend/app/services/report_pdf_download_service.py:94) · [Company V2 下载](/Users/kaffy/Documents/TradingAgents/backend/app/services/company_v2_report_pdf_service.py:97) · [读取指纹校验](/Users/kaffy/Documents/TradingAgents/backend/app/services/verified_report_revision.py:96)

```python
# If already downloaded and file exists, skip
if registered_url == pdf_url and doc.download_status == "downloaded" and doc.local_path:
    local = Path(doc.local_path)
    if local.exists():
        return {"status": "exists", "report_id": report_id, "reason": "already downloaded", "local_path": str(local)}
```

## 4. 验收结果与评分

| 项目 | 独立结果 |
|---|---|
| 后端 | 56 个文件，1,083 项通过，4 项真实数据库用例默认跳过。 |
| PostgreSQL | 私有 Unix 套接字的 PostgreSQL 17.11 复跑 R7 至 R9 共 52 项通过，其中 4 项使用真实数据库。实例已清理。 |
| 前端、构建及迁移 | 8 个文件、110 项通过，生产构建和 Alembic 离线升降级通过。唯一 head 为 `u9v0w1x2y3z4`。 |
| 正式原件 | 现金流、基本 EPS、稀释 EPS 正例与原件一致。原件指纹、单元格及固定草稿观测见清单。 |
| 目标环境 | 真实模型对抗、目标浏览器、部署配置下的负载和完整登录链仍待验。历史修订版本、正式索引覆盖及东方财富报价观察时间待补。 |

### 本地固定请求基线

使用同一正式半年报和现金流问题，每档 8 次请求。实际 Copilot 读取并验证原件，数据库、Redis、检索和模型使用进程内替代件。计时从取得并发槽开始，每档 P95 按最近秩法取样。结果仅覆盖本机路径。

| 并发 | 冷缓存 P50 / P95 | 热缓存 P50 / P95 | 成功数 |
|---:|---:|---:|---:|
| 1 | 0.38 / 0.44 秒 | 0.36 / 0.42 秒 | 16/16 |
| 4 | 1.48 / 1.57 秒 | 1.51 / 1.58 秒 | 16/16 |
| 8 | 3.10 / 3.15 秒 | 3.21 / 3.28 秒 | 16/16 |

热缓存 24 次均命中，模型和检索调用为零，仍有 24 次原件读取和解析。生产时延、超时率和模型 token 继续由目标环境验收。 [原件重验入口](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_chat_copilot_agent.py:1473)

| 维度 | 得分 | 理由 |
|---|---:|---|
| 逻辑链条 | 7/10 | 原件与事实 ID 可追溯，标题状态错误仍可贯穿到发布。 |
| A 股领域正确性 | 5/10 | 官方正例一致，母公司/合并和扣非指标仍有反例。 |
| LLM 工程 | 7/10 | 发布和降级已收口，事实提取错配会被确定性渲染。 |
| 代码质量 | 7/10 | 定向与真实数据库回归可复跑，本地原件恢复缺口仍在。 |
| 安全合规 | 7/10 | 隔离回放、未知 ID 与篡改字节拒绝通过，真实对抗和对外范围待验。 |

默认多 Agent 辩论、投票与交易执行在本轮为 N/A，原因是验收范围为默认研究问答。涉及交易和监管具体规则时需核实最新要求。

## 5. 放行决定与收尾条件

**结论为第十轮验收未通过对外放行。** 对外投研和自动决策暂缓。当前可继续用于人工核对的个人研究，财报数字逐项对照正式原件。

| 优先级 | 收尾条件 |
|---|---|
| P0 主体解析 | 标准化编号和续表标记，所有可识别的财务表标题切换都清空状态。母公司、合并、未知及附注的正反例覆盖同页与跨页。验收口径错误金额进入正文、引用和快照的次数为零。 |
| P1 指标与恢复 | 把扣非基本 EPS 单列，验证普通、稀释和扣非三种口径。两条下载路径对原件损坏、缺指纹和重下失败都返回明确状态，真实重新下载成功后可通过 Copilot 读取。 |
| 同一候选的环境验收 | 修复后在目标配置复验两个问财报入口、真实模型对抗、目标浏览器、旧缓存、断线及固定负载。真实历史版本和观察时间能力按样本覆盖独立放行。保留报告事实、部署配置和验证结果的同一版本证据。 |

## 6. 交付与边界

本轮仅新增评审与复现记录。未修改业务代码或应用迁移。所有新增反例使用真实应用路径，数据库和模型按复现需要分别使用隔离实例或固定替代件。证据样本和运行边界见清单。 [第十轮复现与验证清单](/Users/kaffy/Documents/TradingAgents/docs/reviews/chatbot_review_2026-11-09_r10_reproductions.json)
