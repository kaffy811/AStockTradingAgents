# HKNA 工程评审 25 · Gemini 网站基线验收

## 1. 评审范围

**Gemini 已通过本地系统模型验收，可以作为代码默认模型。生产基线暂不放行。** 本轮独立复验了系统模型、主聊天 SSE 与 JSON、问财报、证据回读和发布门禁。公开就绪接口返回 `baseline-fd942a42820e`、数据库版本 `y3z4a5b6c7d8`、`report_rag_enabled=false`。该响应只确认现网服务就绪，无法确认运行中的模型或实际调用。项目根目录与后端目录均读到 Gemini 配置和非空密钥，财报与基本面设置跟随系统模型。 [开发记录](../../update_report/update_216.md) · [现网就绪接口](https://aastock.cloud/api/v1/health/ready)

## 2. 当前架构

```text
用户 → 主 Chat SSE / JSON → 共用轮次服务 → 意图与证据检索
   └→ 问财报 → 用户与全局配额 → 同一财报事实选择链
   → 财报索引定位 → 核验 PDF 指纹、证券、报告期与表格单元格
   → Gemini 选择当前事实 ID → 代码生成正文、证据和快照

通用分析 → 系统模型工厂 → Gemini 同步、异步或流式接口
确定性行情与公告查询 → 已有数据网关 → 代码发布
```

Gemini 使用 Google 的兼容接口。本轮没有开启搜索工具，行情时效仍由行情网关和观察时间决定。 [模型工厂](../../../backend/app/llm/factory.py#L57) · [财报模型选择](../../../backend/app/llm/report_fact_selector.py#L11) · [Google 兼容接口](https://ai.google.dev/gemini-api/docs/openai)

## 3. 已验证

| 验收项 | 结果 |
|---|---|
| 真实 Gemini 连接 | `gemini-3.8-flash`。模型测试路由 HTTP 200，同步和流式收到预期标记。单次耗时分别为 2.08、1.14、2.58 秒。测试路由使用隔离认证。 |
| 独立问财报 | 真实 PostgreSQL、Redis、网站应用入口和隔离账号 JWT。云南锗业三季报索引 18 个片段，严格就绪 HTTP 200，财报状态为 `ready`。冷请求调用 Gemini 一次，模型耗时 2.24 秒，返回累计基本 EPS 0.269 元/股，事实 ID 校验通过，证据指向原文第 2 页。结果标记 `partial_success`，财务事实可核验。 |
| 主聊天与回读 | 同一财报问单季基本 EPS，SSE 返回 0.156 元/股，模型耗时 2.61 秒。相同轮次键的 JSON 重放返回同一结果，额外 Gemini 调用为零。证据接口 HTTP 200，可读回一条带哈希的快照。 |
| 模型超时 | 隔离注入超时，返回 `partial_success / REPORT_LLM_TIMEOUT`。累计 EPS 及原文证据与成功请求一致。 |
| 定向回归 | 后端 26 项，前端 34 项。覆盖模型选择、错误归一、流式、财报准确性、同键恢复和证据展开。未重跑全量套件。 |

公开报告的原件证据用于校验两种 EPS 口径。测试耗时为单次观测，目标环境没有做并发负载或真实登录浏览器验收。 [云南锗业三季报原文第 2 页](https://static.cninfo.com.cn/finalpage/2026-10-21/1225612953.PDF#page=2)

## 4. 生产阻塞与风险

### G25-01 · P0 · 普通账号可绕过模型调用预算

**事实。** 通用路由挂载了两个模型测试接口。`/llm/test` 和 `/llm/test-pro` 只检查登录，直接将用户正文发送给系统模型。未看到管理员限制、请求长度上限或共享配额接入。财报接口的用户与全局配额只保护财报生成。 [路由挂载](../../../backend/app/routers/__init__.py#L7) · [诊断入口](../../../backend/app/routers/llm.py#L21) · [财报配额](../../../backend/app/services/report_generation_budget.py#L43)

```python
async def test_flash(
    body: ChatRequest,
    _: User = Depends(get_current_user),
):
    return await _test_model(body.message)
```

**推断。** 如果目标环境未在代理层封闭这些入口，登录账号可持续消耗同一 Gemini 项目的配额，挤占正常业务。未对生产发起压测。发布前将诊断入口限制为内部或管理员访问，限制输入，所有实际模型调用接入按用户与全局计数的共享门禁。Redis 不可用时拒绝新增模型消耗。

### G25-02 · P1 · 发布门禁无法证明目标容器实际调用 Gemini

**事实。** 就绪接口验证数据库和 Redis。主聊天冒烟请求为确定性行情；财报仅在 `report_rag_enabled=true` 时执行。财报冒烟体未设 `force_refresh`，验收校对答案和证据，没有断言实际供应商、模型和本轮调用记录。 [严格就绪](../../../backend/app/core/release_readiness.py#L88) · [行情与财报冒烟](../../../scripts/release_gate.py#L300) · [财报答案缓存](../../../backend/app/agent/report_chat_copilot_agent.py#L1334)

```python
if probe.request(origin, "/health/ready").get("report_rag_enabled") is True:
    fixture = manifest.report_fixture
    require(fixture, "REPORT_SMOKE_FIXTURE_REQUIRED")
```

**推断。** 缓存命中、RAG 关闭或旧模型仍在使用时，现有检查可能放过模型切换。为 Gemini 基线添加必跑冷请求，固定候选摘要、模型和报告 ID，关闭答案缓存命中，校验事实 ID 与报告期，通过服务端审计确认本轮 Gemini 成功一次。公开健康接口继续保持低成本。

### G25-03 · P1 · 流式失败可追加一次模型请求，用量目前难以核对

**事实。** Gemini SDK 已关闭自动重试。通用金融 Agent 的流式异常会另发异步请求，失败类型没有参与回退决策。Gemini 文本客户端没有采集或暴露模型返回的 token 用量。 [Gemini 请求配置](../../../backend/app/llm/gemini_client.py#L33) · [流式失败回退](../../../backend/app/agents/financial_agent.py#L1266) · [Gemini 生成接口](../../../backend/app/llm/gemini_client.py#L44)

```python
except Exception as exc:
    log.warning("FinancialAgent: LLM streaming failed: %s", exc)
    try:
        from app.llm.factory import get_llm_client
        llm2 = get_llm_client()
```

**推断。** 凭据无效、拒绝和额度耗尽时可能发出重复请求。为可重试错误单独定义策略并计入同一预算，记录供应商、模型、成功或失败、耗时、调用次数及 token 用量。用故障注入验收鉴权、429、流中断和超时。

## 5. 模块验收

| 模块 | 状态 | 放行前检查 |
|---|---|---|
| 系统模型与适配器 | 隔离通过 | 固定候选加载同一有效模型配置。 |
| 主 Chat 财报分支、问财报 | 隔离通过 | 目标代理、真实账号、刷新及证据回读。 |
| 财报索引 | 单个真实样本通过 | 目标环境持久化原件和索引，重建候选后可继续问答。 |
| 通用研究、完整综合分析 | 路由和传输定向通过 | 用完整业务样本和真实数据复验，记录延迟、用量与降级。 |
| 调用预算、发布门禁 | 生产阻塞 | 完成 G25-01 和 G25-02，并核对故障时实际调用次数。 |

## 6. 最难的环节

生产切换需要把固定镜像、私有运行配置、报告索引及一次实际模型调用关联起来。各自通过测试无法证明目标容器同时具备这些条件。现有报告校验已能证明答案来自原表，下一步应在同一个发布候选上补齐调用与证据的联合验收。

## 7. 优先级

- **P0** 收紧诊断入口，并接入全局和账号预算。
- **P1** 在发布门禁增加 Gemini 冷请求、同键回读与故障次数断言。随后完成目标代理、浏览器和固定负载验收。
- **P2** 按模型记录延迟、超时和 token 分布，观察稳定后再调整阈值。

## 8. 建议下一步

构建并固定 Gemini 候选镜像，在私有候选完成两项生产门禁修复后，使用目标服务器和真实登录运行同一份 `002428.SZ` 财报冒烟。只有冷请求成功调用 Gemini、SSE 可回读同一证据、限流和回切均通过，才将该镜像标记为生产基线。 [固定候选发布流程](../../../docs/deployment_docker.md#d2-f-私有候选发布门禁)

## 9. 附录

- 候选配置 `LLM_PROVIDER=gemini`、`GEMINI_MODEL=gemini-3.8-flash`、`REPORT_CHAT_MODEL_PROVIDER=system`、`AI_PROVIDER=system`。财报模型覆盖留空即可继承系统配置。密钥保存在后端私有运行配置。 [配置说明](../../../docs/deployment_docker.md#gemini-系统模型与-api-key)
- 独立问财报固定报告 ID、`force_refresh=true`、`use_memory=false`，问年初至报告期末的基本每股收益。主聊天问同一证券的第三季度基本每股收益，SSE 与 JSON 共用同一轮次键。先检查累计与单季口径，再核对证据指纹与调用次数。
- 本轮执行了 5 次短 Gemini 请求。现网仅做只读就绪探测，未变更生产配置或切流。
