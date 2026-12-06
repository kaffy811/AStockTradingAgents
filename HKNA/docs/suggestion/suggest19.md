# HKNA Engineering Suggestion Report 19

**TradingAgents｜A 交付独立复验及 D03 准备**

适用候选为 `release/demo-staging@e457475` 的工作区，开发记录列出的 23 个文件指纹均匹配。 [第一步开发记录](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/update_199.md) · [三项 P0 开发契约](/Users/kaffy/Documents/TradingAgents/HKNA/docs/suggestion/suggest18.md)

## 1. 评审范围

**A01、D01、D02 本地复验通过，候选继续暂缓上线。** 独立核对动态翻译关闭、原文回退、迁移阻断和严格就绪。补测发现发布流程缺少迁移成功后的可验证恢复路径，回切钩子失败后也缺少公共入口状态核对。真实容器、Google 登录、目标代理切流及回切仍属 D03。

## 2. 当前架构

```text
英文请求 → 原文／静态译法；动态译文 API 返回不可重试的关闭状态
旧服务接流 → 发布预检 → 迁移及版本核对 → 私有候选
           → 严格就绪及认证 → 旧镜像回读 → 切流
           → 公共入口复查失败 → 代理回切并回读
恢复缺口 → 迁移成功后重跑遇到新库版本或残留候选
恢复缺口 → 回切钩子失败会中断公共入口复查
```

[翻译策略](/Users/kaffy/Documents/TradingAgents/backend/app/services/english_localization_service.py:19) · [严格就绪](/Users/kaffy/Documents/TradingAgents/backend/app/core/release_readiness.py:74) · [发布控制器](/Users/kaffy/Documents/TradingAgents/scripts/release_gate.py:304)

## 3. 独立通过项

| 项目 | 结果 |
|---|---|
| A01 | 真实隔离 PostgreSQL 预填反向译文，经过真实 FastAPI 路由运行 12×32 项、显式重试及英文新闻。模型调用、新缓存写入和旧错译回流均为 **0**。 [A01 回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_original_english_release.py:17) |
| D01 | 替代发布命令注入迁移退出 42、超时、迁移前后版本不符。候选启动、切流及停止旧服务均为 **0**。 [发布故障回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_release_gate.py:34) |
| D02 | 真库注入错误版本、缺表、缺去重约束、证据触发器缺失或停用。严格就绪返回 503。必需 Redis 不可用使用替代件验证。普通探活仍可返回 `200 / degraded`。 [就绪回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_release_readiness.py:20) |
| 浏览器与导出 | Chrome 157.0.8103.38 使用新生产构建和替代 API，原文报告、Markdown 下载及打印均通过。只查询翻译能力，零动态翻译请求。Excel 的原文标记与数值类型由前端测试覆盖。 |
| 测试与迁移 | 前端全量 85 文件、**861 项通过**。独立后端聚焦选集 **12 项通过、9 项环境用例跳过**，隔离 PostgreSQL 套件另 **95 项通过**。本机生产构建和从空库经 `u9v0w1x2y3z4` 升至 `v0w1x2y3z4a5` 的严格结构核对通过。原报告 110 项后端定向为不同选集。 |

## 4. D03 前的补齐项

| 编号 | 优先级 | 事实与影响 | 建议 |
|---|---|---|---|
| S19-01 | P1 | 【事实】用同一清单注入迁移成功、候选启动失败。旧流量保留，第二次执行因数据库已到候选版本，被 `DATABASE_PREFLIGHT_FAILED` 拒绝。若候选启动成功但认证失败，第二次则先被 `CANDIDATE_PROJECT_IN_USE` 拒绝。【影响】目前无法按已记录的清单从中断点恢复，人工重填迁移前版本或处理容器容易误操作。 | 补显式恢复模式或等价的受控操作手册。验证旧流量、原迁移记录、同一镜像和目标结构。数据库已经是预期版本时只核验结构。只复用或清理已验证的私有候选。 |
| S19-02 | P1 | 【事实】模拟切流后公共检查失败，再令回切钩子退出非零。控制器退出并报告钩子失败，未再检查公共入口，模拟流量仍指向候选。【影响】操作方缺少已验证的最终路由状态。真实代理的部分成功与超时行为未验。 | 回切钩子应可重复执行。无论钩子退出状态如何，独立探测公共入口，区分旧镜像已恢复、候选仍接流、状态无法确认。记录原始故障、钩子结果和最终核对。状态无法确认时暂停后续发布。 |
| S19-03 | P1 | 【事实】部署指南仍把 `docker compose build / run migrate / up -d` 列为后续部署。静态解析确认基础 Compose 的后端只依赖 Redis，前端直接绑定宿主 80 端口。该命令路径绕过新控制器的迁移后核对、私有候选、认证和切流。实际 Compose 更新过程未在本机执行。 | 生产后续部署章节统一使用清单控制器。将直接 Compose 流程单列为隔离开发或经确认的初始化路径。 |

S19-01 的候选项目检查与迁移前版本校验发生在恢复场景之前。 [候选项目检查](/Users/kaffy/Documents/TradingAgents/scripts/release_gate.py:312) · [迁移前后校验](/Users/kaffy/Documents/TradingAgents/scripts/release_gate.py:319)

```python
self.probe_image(["before", m.previous_head], "DATABASE_PREFLIGHT_FAILED")
self.migrate()
self.probe_image(["after", m.expected_head], "MIGRATED_SCHEMA_INVALID")
```

S19-02 的独立公共验证位于回切调用之后，钩子报错会跳过后续两步。 [回切调用](/Users/kaffy/Documents/TradingAgents/scripts/release_gate.py:345)

```python
except (Exception, KeyboardInterrupt) as exc:
    self.switch("rollback")
    self.probe.identity(m.public_url, m.previous_id)
    replay_smoke(self.probe, m.public_url, smoke)
```

S19-03 的文档片段没有经过清单控制器。 [旧部署说明](/Users/kaffy/Documents/TradingAgents/docs/deployment_docker.md:84) · [基础 Compose 服务依赖](/Users/kaffy/Documents/TradingAgents/docker-compose.yml:89)

```bash
docker compose build
docker compose run --rm migrate
docker compose up -d
```

## 5. 模块验收

| 模块 | 当前状态 |
|---|---|
| 原文模式及旧缓存隔离 | 本地通过，候选仅允许 `off`。 |
| 迁移及严格就绪 | 本地通过，真实目标容器待验。 |
| 发布恢复、失败回切及操作手册 | 以上三项待补齐，纳入 D03。 |
| 共享模型预算、可信财务英文 | B 交付尚未实现，动态英文维持关闭。 |

## 6. D03 的目标环境前提

需要核对当前真实在线旧镜像能否返回预期的 release ID、原文模式，并回读候选提交的轮次和证据。控制器在迁移前检查旧入口，在切流前再次验证旧镜像对新数据的回读。首次采用此门禁时，旧镜像是否具备这些能力仍需目标环境证据。候选与回滚镜像、三个 HTTPS 入口、配置、专用非管理员 Google 账号和可执行钩子都应固定到同一清单。 [清单契约](/Users/kaffy/Documents/TradingAgents/docs/deployment_docker.md:394) · [切流前回读](/Users/kaffy/Documents/TradingAgents/scripts/release_gate.py:330)

## 7. D03 验收顺序

1. 用同一清单在隔离环境分别重演候选启动失败和认证失败。迁移版本保持在已提交的 head，旧服务继续接流。恢复操作验证同一候选并完成检查，迁移执行次数仍为一次。
2. 使用真实目标代理演练切流、候选异常、回切和回切钩子失败。记录公共入口的最终实例、轮次和证据哈希。回切保留迁移后的数据。
3. 从固定镜像走真实 Google 登录、实际代理和正式数据。验证原文关闭模式、行情和财报证据以及 SSE 断流回读。提交镜像标识、迁移记录、代理核对及回滚结果。

## 8. 当前决定

维持暂缓上线。A 交付的上线范围由 D03 决定。B01 至 B03 可独立开发，验收通过后再评估动态英文启用。

## 9. 验证附录

本次新增三个故障探针，使用实际发布控制器及替代命令复现上述恢复行为。Docker CLI 静态解析通过，本机 Docker daemon socket 不可用。验证使用隔离库、临时本机服务和替代钩子，未执行真实切流。
