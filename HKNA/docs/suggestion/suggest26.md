# HKNA 工程评审 26 · 个股页单份财报问答

## 1. 评审范围

**暂缓发布本轮财报问答。** 标准口径和原表链接通过复验，另有两个可导致错误财务答案的 P0。评审覆盖个股页「公司 → 问财报」、所选报告索引状态、独立问财报接口、事实提取和会话记忆。 [开发与验收记录](../../update_report/update_219.md)

## 2. 当前架构

```mermaid
flowchart LR
  A["个股页选择报告"] --> B["认证状态接口检查报告索引"]
  B --> C["问题、证券和 report_id"]
  C --> D["证券与报告期校验"]
  D --> E["按报告检索并核验 PDF"]
  E --> F["提取指标、期间、口径和页行列"]
  F --> G["模型选择事实 ID"]
  G --> H["数值链接或原表缺值提示"]
  F --> H
```

## 3. 已通过的验收

在临时 PostgreSQL 和 Redis 中重新导入云南锗业 2026 年三季报，使用网站实际 HTTP 路由和隔离账号 JWT，模型替换为固定事实选择器。共建立 18 个索引片段。下表七个值均来自 PDF 第 2 页，单季对应第 1 列，累计对应第 3 列。单季经营现金流保留原表的破折号和定位证据，该问法的模型调用为零。 [官方原文第 2 页](https://static.cninfo.com.cn/finalpage/2026-10-21/1225612953.PDF#page=2)

| 指标 | 第三季度单季 | 前三季度累计 |
| --- | ---: | ---: |
| 营业收入 | 631,864,294.37 元 | 1,363,666,355.09 元 |
| 归母净利润 | 101,728,838.83 元 | 175,998,728.35 元 |
| 经营活动现金流量净额 | 该栏未披露 | 183,725,531.08 元 |
| 基本每股收益 | 0.156 元/股 | 0.269 元/股 |

同一所选报告上，问 2025 年三季报或 2026 年半年报均返回 `REPORT_PERIOD_CONFLICT`，事实选择器调用为零。21 项前端定向测试通过，覆盖切换后清除旧结果、提交所选报告 ID，以及数值和缺值证据的 `#page=2` 链接。 [报告选择](../../../backend/app/agent/report_context.py#L220) · [页面回归](../../../frontend/src/tests/companyPageDeadline.test.js#L67)

## 4. 问题与修复条件

### P0 · 「前三季度」被当成第三季度单季

**事实。** 锁定报告 `42428`，提问「前三季度基本每股收益是多少？」返回 **0.156 元/股、单季、第 1 列**，并标为完成。原表前三季度累计为 **0.269 元/股、第 3 列**。同样问「前三季度经营活动现金流量净额是多少？」返回单季栏未披露，实际累计栏有 **183,725,531.08 元**。加上显式年份「2026 年前三季度」后，又触发历史时点限制，无法查询这份已披露的报告。 [季度匹配](../../../backend/app/services/report_fact_publication.py#L34) · [累计约束](../../../backend/app/services/report_fact_publication.py#L166) · [历史时点判断](../../../backend/app/services/research_availability.py#L85)

```python
quarters = _query_quarters(text)
if len(quarters) != 1 or _CUMULATIVE_REQUEST.search(text):
    return None
```

**修复条件。** 统一解析「前三季度」「第三季度」「1–9 月」「年初至报告期末」及可识别的报告期别名。先确认用户问的是已披露财务期间，再校验所选报告与指标区间。单季和累计同时出现时，返回两个可核验列或要求明确选择。用上述 EPS 和现金流反例验证，禁止用单季填补累计或把已披露累计报成未披露。

### P0 · 问题中的公司简称与当前证券冲突时仍发布数值

**事实。** 在 `/stock/002428/report-chat` 锁定 `42428`，问「贵州茅台2026年三季报累计基本每股收益是多少？」返回云南锗业 `002428.SZ` 的 **0.269 元/股**，并进入事实选择。入口冲突检查只比较正文中的证券代码与 URL。 [问财报入口](../../../backend/app/routers/report_chat.py#L324)

```python
bare = _question_cn_references(body.question)
qualified = qualified_cn_codes(code) | qualified_cn_codes(body.question)
security_conflict = bool(bare - {symbol}) or any(
    item.split(".", 1)[0] != symbol for item in qualified
)
```

**影响与修复条件。** 原件和数值都真实，回答对象错误。复用证券名称解析，在检索和事实选择前阻断明确的跨证券名称，返回 `REPORT_SECURITY_CONFLICT`。出现同名或多证券时要求澄清。至少覆盖简称、全称、代码与名称互相冲突、两个主体，以及「本公司」这类依赖当前页的合法问法。

### P1 · API 允许同一会话读取另一份报告的记忆

**事实。** 当前组件以证券和报告 ID 分配会话标识。服务端用账号与客户端会话标识生成哈希，Redis 记忆键再追加证券。隔离库注册同一证券的两个独立报告 ID，复用同一会话标识。第一份完成后，第二份请求返回 `turns_loaded=1`，其报告上下文仍正确指向第二份。短追问会用前一轮问题扩充检索关键词。 [前端会话键](../../../frontend/src/components/fundamentals/ReportChatPanel.vue#L344) · [账号会话绑定](../../../backend/app/routers/report_chat.py#L212) · [Redis 记忆键](../../../backend/app/agent/report_chat_session_memory.py#L30) · [检索扩词](../../../backend/app/agent/report_chat_copilot_agent.py#L195)

```python
digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()
return f"{_KEY_PREFIX}:v2:{digest}:{ts_code.upper()}"
```

**修复条件。** 服务端在报告锁定后按账号、证券和报告 ID 读取与写入记忆。用同一账号与客户端会话标识做两份报告交叉测试，第二份首次提问的 `turns_loaded` 应为零，同一份报告的追问继续可用。

### P1 · 原件丢失时页面仍报告已建立索引并允许提问

**事实。** 在隔离环境保留原件登记、哈希和索引，仅临时移走 PDF。状态接口仍返回 `ready`，正式提问返回 `NO_VERIFIED_REPORT_FACTS`，模型调用为零。状态查询只检查路径字段非空和哈希格式，前端用该状态启用输入。 [状态检查](../../../backend/app/services/report_chat_status.py#L42) · [前端启用条件](../../../frontend/src/components/fundamentals/ReportChatPanel.vue#L282) · [原件校验](../../../backend/app/services/verified_report_revision.py#L135)

```python
fingerprint = await db.scalar(select(ReportDocument.file_sha256).where(
    ReportDocument.id == report.report_id, ReportDocument.local_path.is_not(None),
))
```

**修复条件。** 状态接口在允许的持久目录检查文件可读，保留问答时的全文哈希和身份校验。缺失时返回可恢复的原件状态，界面引导恢复或重查。重建容器、移走文件及恢复原件后分别核对状态。另需验证同 URL 更正后的原文链接仍可回到答案使用的版本。

## 5. 模块验收

| 模块 | 状态 |
| --- | --- |
| 报告选择与显式年份、报告类型冲突 | 标准用例通过 |
| 标准指标、单位、单季和累计列、缺值证据 | 真实 PDF 样本通过 |
| 自然语言期间和证券解析 | 两项 P0，阻塞发布 |
| 报告会话隔离与原件状态 | 两项 P1，已复现 |
| 目标浏览器、真实登录和真实 Gemini | 本轮未验 |

## 6. 当前最难的环节

报告 ID、PDF 哈希和单元格都能正确绑定，仍需在发布前核对它们与用户问题中的证券和期间一致。上述两个 P0 均可在模型选择之前复现，修复应落在意图解析和数据准入。

## 7. 优先级

先处理两项 P0，再修复服务端记忆范围与原件状态。回归需使用真实 PDF、正常 HTTP 路由和同一隔离账号。

## 8. 建议下一步

以本文的四项反例作为固定候选的验收样本。全部通过后，用同一组镜像验证目标环境真实登录、浏览器点击原表和 Gemini 冷请求，再走既有发布门禁。 [发布说明](../../../docs/deployment_docker.md)

## 9. 验证边界

独立复跑的后端子集为 **152 通过、2 跳过、3 失败**。失败项来自旧 `test_phase6j_report_chat_copilot.py` 的超时回退、证据缓存命中及索引快路径用例。旧测试仍替换 DeepSeek，当前代码经统一选择器调用。显式设 DeepSeek 后单独复跑三项仍失败，需将测试替代点对齐到现有选择器并复验预期。该批次与开发记录所列 241 项范围不同。 [旧测试](../../../backend/tests/fundamental/test_phase6j_report_chat_copilot.py#L537) · [现有选择器调用](../../../backend/app/agent/report_chat_copilot_agent.py#L1565)
