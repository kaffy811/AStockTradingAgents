# HKNA Engineering Suggestion Report 17

**TradingAgents｜生产重新部署独立复评**

2026-11-09 · `release/demo-staging` · HEAD `e457475a99acd7c6d475d27abb379854fc741206`。核对前后端 211 个候选文件，汇总指纹与报告一致。部署脚本、Compose 和健康接口另行检查。 [原生产评审](/Users/kaffy/Documents/TradingAgents/HKNA/docs/suggestion/suggest16.md)

## 1. 评审范围

**维持暂缓上线。** 独立复现三项 P0。使用实际 FastAPI 路由、替代模型和临时 PostgreSQL 验证翻译。部署命令及 HTTP 返回由隔离替代件注入。未连接生产数据库、真实模型或生产 Docker 服务。

## 2. 当前架构

```text
英文页面与导出 → 翻译 API ─┐
英文个股新闻 → 后台预热 ──┴→ 本地任务队列 → 模型 → 字面量校验
                                             → 内存和 PostgreSQL 缓存 → 英文展示与导出
部署检查 → 构建 → 停旧服务 → 迁移 → 启动候选 → HTTP 状态检查
```

两条翻译路径已经汇入同一个服务，是实施总开关和统一预算的切入点。 [翻译 API](/Users/kaffy/Documents/TradingAgents/backend/app/routers/localization.py:23) · [新闻预热](/Users/kaffy/Documents/TradingAgents/backend/app/routers/stocks.py:451) · [翻译服务](/Users/kaffy/Documents/TradingAgents/backend/app/services/english_localization_service.py:101)

## 3. 可保留的工程边界

- 前端静态词典及受控英文模板可继续展示已知文本。业务数据保留原始内容，翻译处于展示层。 [静态词典与模板](/Users/kaffy/Documents/TradingAgents/frontend/src/utils/englishPresentation.js:8) · [展示入口](/Users/kaffy/Documents/TradingAgents/frontend/src/utils/englishPresentation.js:204)
- 翻译按账号划分缓存键，已有同进程去重、队列上限和并发门禁。预算按实际模型请求单独约束。 [缓存键](/Users/kaffy/Documents/TradingAgents/backend/app/services/english_translation_service.py:41) · [并发配置](/Users/kaffy/Documents/TradingAgents/backend/app/services/english_localization_service.py:42)
- 保留现有探活响应，切流使用独立就绪门禁。业务认证冒烟独立执行，覆盖实际会话和依赖。 [探活接口](/Users/kaffy/Documents/TradingAgents/backend/app/routers/health.py:34)

## 4. 生产阻塞

| # | 严重度 | 独立事实与影响 | 修复要求 |
|---|---|---|---|
| P0-1 | P0 | 普通账号顺序提交 12 批不同文本，每批 32 项并设 `retry=true`。真实路由接受全部请求，替代模型 **384 次调用**，真实隔离 PostgreSQL **384 条缓存记录**。串行请求足以越过只控制同时工作量的门禁。【推断】使用付费模型时可持续消耗共享额度。 | 逐次模型调用前，原子检查并预留账号与全局预算，两个 worker 共用计数。仅允许服务端已知可重试的失败项走重试。预算依赖不可用时不创建付费任务。 [请求模型](/Users/kaffy/Documents/TradingAgents/backend/app/routers/localization.py:12) · [重试分批](/Users/kaffy/Documents/TradingAgents/backend/app/services/english_localization_service.py:114) |
| P0-2 | P0 | 受控模型把净利润同比下降 20% 翻成增长 20%，把未通过审计翻成已通过。两条都返回 `ready`，写入真实隔离 PostgreSQL。替换服务实例后，API 从缓存重放两条错误结果，模型增量为零。【事实】英文页面和导出消费该状态。【推断】用户可能据反向译文得出错误判断。 | 财务关键信息用结构化事实和受控英文模板。无法核对时保留原文或停用相应英文导出。隔离旧译文缓存，同时覆盖页面和导出。 [字面量校验](/Users/kaffy/Documents/TradingAgents/backend/app/services/english_translation_service.py:57) · [写入及回读](/Users/kaffy/Documents/TradingAgents/backend/app/services/english_localization_service.py:92) · [导出入口](/Users/kaffy/Documents/TradingAgents/frontend/src/utils/englishPresentation.js:259) |
| P0-3 | P0 | 替代迁移退出 42 时，真实脚本依然发出先停旧服务、迁移、启动候选三条命令，最终才退出 1。将迁移改为退出 0，仅保留健康响应 `200 / degraded`，脚本整体退出 0 并报告健康。独立调用真实健康路由，数据库不可用时同样收到 `200 / degraded`。 | 发布流程在迁移和版本校验成功前保留旧服务。候选只有通过严格就绪检查和认证冒烟后才切流。迁移失败或候选未就绪时保留旧流量。 [停旧服务](/Users/kaffy/Documents/TradingAgents/scripts/deploy_smoke_check.sh:211) · [迁移后启动](/Users/kaffy/Documents/TradingAgents/scripts/deploy_smoke_check.sh:236) · [健康判断](/Users/kaffy/Documents/TradingAgents/scripts/deploy_smoke_check.sh:293) |

P0-1 的新文本重试会绕过普通四项批处理，拆成逐项模型任务。 [任务分批](/Users/kaffy/Documents/TradingAgents/backend/app/services/english_localization_service.py:127)

```python
while missing:
    batch, size = [], 0
    while missing and len(batch) < (1 if retry else 4):
```

P0-2 的核心检查比较数字集合及原文标识符，增减与否定语义未参与校验。 [发布校验](/Users/kaffy/Documents/TradingAgents/backend/app/services/english_translation_service.py:57)

```python
if Counter(_NUMBERS.findall(source)) != Counter(_NUMBERS.findall(target)):
    raise ValueError("translation changed numeric facts")
for literal in re.findall(r"https?://[^\s<>，。；！？]+|\{\w+\}", source):
    if target.count(literal) != source.count(literal):
        raise ValueError("translation changed an identifier")
```

P0-3 的脚本以状态码通过健康检查。补测 `/health/deep` 时，替代数据库、扩展和财报表可用，单独令 Redis 探针失败。结果为 HTTP 200，顶层 `status=ok`，Redis 子项为 `error`。该接口只枚举财报表，未校验轮次、证据表和迁移版本。 [脚本检查](/Users/kaffy/Documents/TradingAgents/scripts/deploy_smoke_check.sh:295) · [深度检查 Redis 子项](/Users/kaffy/Documents/TradingAgents/backend/app/routers/health.py:106) · [深度检查表范围](/Users/kaffy/Documents/TradingAgents/backend/app/routers/health.py:133)

```bash
if [[ "${HEALTH_HTTP}" == "200" ]]; then
  pass "Backend health: HTTP ${HEALTH_HTTP} — ${HEALTH_BODY}"
```

## 5. 模块验收

| 模块 | 本次结论 |
|---|---|
| 翻译准入 | 现状阻塞。队列容量无法限制时间窗口内的调用量。 |
| 财务语义和译文缓存 | 现状阻塞。错误结果已在真实库验证可重放。 |
| 英文界面及导出 | 限范围发布需要联动验证。现有动态失败会显示翻译错误，导出可能抛错。 [页面错误路径](/Users/kaffy/Documents/TradingAgents/frontend/src/utils/englishPresentation.js:206) · [导出等待](/Users/kaffy/Documents/TradingAgents/frontend/src/utils/englishPresentation.js:259) |
| 迁移及切流 | 现状阻塞。候选启动条件与迁移结果未绑定。 |
| 目标容器与真实业务依赖 | 未验。需要同一镜像和部署配置的隔离验收。 |

## 6. 最小可放行范围

若近期只需恢复个人研究服务，可将动态英文翻译排除在该候选的启用范围。服务端开关必须在读取译文缓存和创建任务前生效，覆盖直接 API 与新闻预热。前端保留静态英文文案及明确标记的原文回退，停止翻译轮询和旧动态译文读取。导出保留可用的原文版本，英文事实核验通过后再启用英文导出。

该路径仍须通过迁移、严格就绪、认证冒烟和回滚。若需要在本次候选启用动态英文翻译，则 P0-1、P0-2 的完整预算和语义控制同样是放行条件。

## 7. 开发和放行顺序

| 步骤 | 开发 | 验收 |
|---|---|---|
| 1 · 关闭动态翻译入口 | 单一服务端开关覆盖 API、预热和旧缓存读取，浏览器按能力回退到明确标记的原文。 | 普通账号、`retry=true`、新闻预热、页面及导出均为零模型调用。预填错译缓存后仍无错误译文。旧客户端也无法用 API 启动翻译。 |
| 2 · 建立部署门禁 | 迁移、版本验证、候选就绪、认证冒烟、切流依次执行。候选启用的依赖逐项定义。生产等价验收使用 Alembic 管理结构。 | 迁移退出 42 时旧服务仍承接流量，候选不启动或切流。迁移成功但 DB、必需 Redis、版本或关键结构异常时就绪失败。通过后再切流。演练回滚到保留的旧镜像，并确认聊天和证据仍可读。 |
| 3 · 固定候选并做隔离验收 | 记录干净检出的提交、镜像标识、配置和迁移起止版本。用目标代理、完整登录和真实依赖测试启用功能。 | 记录真实行情与财报出处、两条问答入口、同键断流恢复、模型调用数和负载。重新启用翻译时另测双 worker 账号及全局预算、预算存储故障、旧缓存、财务语义和导出。 |

就绪检查覆盖候选预期 Alembic 版本和启用功能依赖的核心表、去重约束及证据不可变机制。现有降级会删除轮次和证据表，优先验证旧镜像可在扩展后的结构上继续运行，生产回滚按兼容方案保留数据。 [轮次迁移](/Users/kaffy/Documents/TradingAgents/backend/alembic/versions/2026_11_09_0001_chat_turns.py:13) · [证据迁移](/Users/kaffy/Documents/TradingAgents/backend/alembic/versions/2026_11_07_0001_chat_evidence_snapshots.py)

## 8. 当前开发起点

先交付**动态翻译关闭与原文回退**，以及**迁移失败即终止、就绪后切流**两个可独立测试的变更。现候选继续暂缓重新部署。启用范围仍以个人研究和人工核对为限，生产重新放行另行验收。

## 9. 验证记录

- 独立通过 **865 项前端全量、52 项英文相关后端测试**及本机生产构建。构建有既有分块告警。原评审的 344 项定向与迁移往返是独立记录，本次未重复全部选集。
- 指纹使用按路径排序的候选文件，依次累加 UTF-8 路径、空字节及原始文件 SHA-256 摘要，得到报告中的 211 文件汇总值。
- 三项 P0 复现及额外健康反例仅使用临时实例、替代模型及替代 Docker 命令。本次交付为独立复评和放行门槛。
