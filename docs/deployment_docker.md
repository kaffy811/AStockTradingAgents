# Phase D1 — Docker 部署指南

**版本：** MVP v0.8  
**架构：** Frontend Nginx + Backend FastAPI + Redis（Supabase 云端 PostgreSQL）  
**更新日期：** 2026-05-30

---

## 架构概览

```
浏览器 / 小程序 / App
        │
        ▼ :80
┌─────────────────────────────────────────────────────┐
│  Docker Compose                                      │
│                                                      │
│  frontend (nginx:alpine)                             │
│  ├── GET /          → serve dist/ (Vue SPA)          │
│  └── /api/v1/*      → proxy → backend:8000           │
│                              │                       │
│  backend (python:3.12-slim)  │                       │
│  ├── FastAPI + uvicorn       │                       │
│  └── → redis:6379            │                       │
│                              │                       │
│  redis (redis:7-alpine)      │                       │
│  └── 仅内网，不对外暴露       │                       │
└─────────────────────────────────────────────────────┘
        │
        ▼ (外部云端)
Supabase PostgreSQL
（不在 Docker Compose 中自托管）
```

**设计原则：**
- 只有 `frontend:80` 对外暴露，`backend` 和 `redis` 仅在内部 Docker 网络可见
- 浏览器通过 Nginx 同源访问 `/api/v1`，不产生 CORS 跨域请求
- `VITE_API_BASE=/api/v1`（相对路径）在 build 时注入 JS bundle，镜像可跨域名复用
- PostgreSQL 继续使用 Supabase 托管，Docker Compose 不管理数据库生命周期

---

## 前提条件

- Docker Engine ≥ 24
- Docker Compose v2（`docker compose` 命令，不是旧版 `docker-compose`）
- Supabase 项目已创建，获取 Transaction Pooler 连接字符串（端口 6543）
- Gemini API Key（启用文本模型时）

---

## 生产发布与恢复

生产版本、镜像及配置变更统一通过 [私有候选发布门禁](#d2-f-私有候选发布门禁)。使用固定镜像和经核准的清单，保留已验证旧版本接流，完成迁移、严格就绪和认证后才切流。

```bash
bash scripts/deploy_smoke_check.sh /absolute/path/release-manifest.json
```

空库初始化和首个兼容基线需要单独批准及隔离验证。下文直接 Compose 命令面向隔离开发项目。

## 隔离开发项目初始化

### 1. 克隆项目并准备环境变量

```bash
git clone <repo>
cd TradingAgents

# 从模板复制 .env
cp .env.example .env
```

### 2. 填写 `.env`

用编辑器打开项目根目录的 `.env`，填写数据库连接、JWT 密钥和 Gemini API Key。

```dotenv
# Supabase Transaction Pooler URL（端口 6543）
DATABASE_URL=postgresql+asyncpg://user:password@host:6543/postgres

# JWT 密钥，64 字符随机串
# 生成命令：python3 -c "import secrets; print(secrets.token_hex(32))"
SECRET_KEY=your-64-char-random-secret

LLM_PROVIDER=gemini
GEMINI_MODEL=gemini-3.8-flash
GEMINI_API_KEY=<从 Google AI Studio 获取的密钥>
```

> **注意：** `CORS_ORIGINS` 必须是 JSON 数组格式，不能是逗号分隔字符串（见常见问题 5）。

### 3. 构建并启动（含迁移）

```bash
# 使用隔离项目与测试数据库
docker compose build
docker compose up -d redis
docker compose run --rm migrate
docker compose up -d backend frontend
```

### 4. 验证部署

```bash
# 前端可访问
curl http://localhost/

# 后端健康检查（通过 Nginx 代理）
curl http://localhost/api/v1/health

# 查看所有容器状态
docker compose ps

# 实时查看后端日志
docker compose logs -f backend

# Redis 连通性
docker compose exec redis redis-cli ping
# 预期输出：PONG
```

---

## 浏览器端验证清单

打开 `http://localhost`，按以下顺序验证：

| # | 操作 | 预期结果 |
|---|------|---------|
| 1 | 打开首页 | 显示登录界面，无 Console 报错 |
| 2 | 注册 / 登录 | 成功，跳转综合分析页 |
| 3 | 分析 CN/600519 | 约 35–45s 返回分析报告 |
| 4 | 技术面图表 | K线 + MA + 成交量图表显示 |
| 5 | 保存报告 | 保存成功，显示"已保存" |
| 6 | 打开历史报告 | 报告详情页含图表和正文 |
| 7 | 自选股页面 | 添加 CN/600519，卡片显示 |
| 8 | DevTools Network | 所有 `/api/v1/*` 请求 HTTP 200，无 `CORS policy` 红字 |
| 9 | DevTools Console | 无红色 JS error，无 Vue warning |

---

## 隔离开发项目运维

```bash
# 停止（保留数据卷）
docker compose down

# 停止并删除所有卷（Redis 缓存清空）
docker compose down -v

# 只重启某个服务
docker compose restart backend

# 强制重新构建某个服务（不影响其他服务）
docker compose build --no-cache frontend
docker compose up -d frontend

# 查看所有日志
docker compose logs -f

# 进入容器调试
docker compose exec backend bash
docker compose exec redis redis-cli
```

---

## 常见问题

### 1. 前端仍然请求 `http://localhost:8000/api/v1`

**原因：** `VITE_API_BASE` 在 build 时没有正确注入，JS bundle 用了 `http.js` 中的 fallback 值。

**排查：**

```bash
# 检查 dist 中的实际 API base URL
docker compose exec frontend grep -r "api/v1" /usr/share/nginx/html/assets/*.js | head -3
# 应看到 "/api/v1"，而不是 "http://localhost:8000/api/v1"
```

**隔离开发修复：**

```bash
docker compose build --no-cache frontend
docker compose up -d frontend
```

生产修复使用新镜像和发布清单。

---

### 2. `/api/v1` 返回 404，或路径变成 `/api/v1/api/v1/...`

**原因：** `nginx.conf` 中 `proxy_pass` 路径写错。

**错误写法（会导致路径重复）：**
```nginx
location /api/v1/ {
    proxy_pass http://backend:8000/api/v1;  ← 错
}
```

**正确写法：**
```nginx
location /api/v1/ {
    proxy_pass http://backend:8000;  ← 正确，不加路径
}
```

**检查：**
```bash
docker compose exec frontend cat /etc/nginx/conf.d/default.conf
```

---

### 3. Redis 不可用

```bash
# 检查 Redis 容器状态
docker compose ps redis

# 检查 Redis 是否响应
docker compose exec redis redis-cli ping

# 查看 backend 日志中的 Redis warning
docker compose logs backend | grep -i redis
```

后端在 Redis 不可用时会静默降级（无缓存运行），不会崩溃。  
若 Redis 容器健康但 backend 连不上，确认 `REDIS_URL=redis://redis:6379`（服务名必须是 `redis`）。

---

### 4. Supabase 数据库连接失败

常见错误日志：
```
asyncpg.exceptions.InvalidPasswordError: password authentication failed
asyncpg.exceptions.TooManyConnectionsError
sqlalchemy.exc.OperationalError: connection refused
```

排查步骤：
1. 确认 `DATABASE_URL` 格式：`postgresql+asyncpg://user:password@host:6543/postgres`
2. 确认使用 **Transaction Pooler 端口 6543**，不是 Direct Connection 5432
3. 在 Supabase Dashboard → Settings → Database → Connection Pooling 复制完整 URL
4. 免费版连接数上限 60，容器重启频繁时注意连接未释放

---

### 5. `CORS_ORIGINS` 解析失败导致 backend 启动报错

**错误日志：**
```
pydantic_settings.errors: error parsing value for field "cors_origins" from source "EnvSettingsSource"
```

**原因：** `CORS_ORIGINS` 必须是 JSON 数组格式。

```dotenv
# 正确
CORS_ORIGINS=["http://localhost","https://yourdomain.com"]

# 错误（逗号分隔字符串不被接受）
CORS_ORIGINS=http://localhost,https://yourdomain.com
```

---

### 6. Alembic 迁移管理（D2-c 已完成）

Alembic 已接入（baseline revision `4b49004d01a6`）。生产部署应使用 Alembic 而非 `create_all`。

#### 6.1 迁移开发与隔离验证

在本地生成迁移，检查 SQL 后用隔离数据库验证。已有数据库的初始化或接管由单独的恢复计划核对实际结构和迁移起点。

```bash
cd backend
uv run alembic revision --autogenerate -m "add foo column to bar table"
uv run alembic current
uv run alembic history --verbose
```

#### 6.2 生产应用与回滚

生产迁移由清单控制器运行。数据库版本异常时按发布检查点恢复。业务回滚走代理回切并保留迁移后的数据。

#### 6.5 create_all 与 Alembic 的边界

| 场景 | 推荐方式 |
|------|---------|
| 本地开发（`ENABLE_CREATE_ALL=true`，默认） | `create_all` 自动创建新表，快速开发 |
| 生产部署（`ENABLE_CREATE_ALL=false`） | 发布控制器核对版本后运行 Alembic |
| 表结构变更（新增列/重命名/删列） | 必须用 Alembic；`create_all` 不处理已有表结构 |
| 全新 schema 初始化 | `alembic upgrade head`（包含 baseline revision） |

> ⚠️ **注意**：不要直接修改已存在的列定义，除非同步创建 Alembic migration。

---

## 环境变量参考

| 变量 | 必需 | 默认值 | 说明 |
|------|------|--------|------|
| `DATABASE_URL` | ✅ 必需 | — | Supabase Transaction Pooler URL，`postgresql+asyncpg://...` |
| `SECRET_KEY` | ✅ 必需 | — | JWT 密钥，≥16 字符，推荐 64 字符随机串 |
| `GEMINI_API_KEY` | 使用 Gemini 时必需 | — | 仅填后端私有运行配置 |
| `REDIS_URL` | 推荐 | `redis://localhost:6379` | Docker 内覆盖为 `redis://redis:6379` |
| `APP_ENV` | 推荐 | `development` | 设为 `production` |
| `DEBUG` | 推荐 | `true` | 设为 `false` 关闭 SQLAlchemy echo |
| `ENABLE_CREATE_ALL` | 推荐 | `true` | 生产设为 `false`，用 Alembic 管理 schema |
| `CORS_ORIGINS` | 推荐 | `["*"]` | JSON 数组格式，生产设为具体域名 |
| `LLM_PROVIDER` | 可选 | `gemini` | 通用聊天与综合分析的文本模型提供商 |
| `GEMINI_MODEL` | 可选 | `gemini-3.8-flash` | Google AI Studio 项目可用的 Gemini 文本模型 ID |
| `AI_PROVIDER` | 可选 | `system` | 基本面分析默认跟随 `LLM_PROVIDER` |
| `OPENAI_API_KEY` | 按功能 | — | 问财报选择 `openai` 时使用 |
| `REPORT_CHAT_MODEL_PROVIDER` | 可选 | `system` | 问财报事实选择器默认跟随 `LLM_PROVIDER`，也可显式选择 `gemini`、`openai` 或 `deepseek` |
| `REPORT_CHAT_MODEL` | 选择 OpenAI 时必需 | — | 问财报可覆盖模型 ID。Gemini 留空时使用 `GEMINI_MODEL` |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | 可选 | `60` | — |
| `REFRESH_TOKEN_EXPIRE_DAYS` | 可选 | `30` | — |

### Gemini 系统模型与 API Key

在 Google AI Studio 创建仅用于 Gemini API 的密钥，并选择项目可用的模型。密钥保存在后端运行配置。 [创建 Gemini API Key](https://aistudio.google.com/apikey) · [Google 密钥指南](https://ai.google.dev/gemini-api/docs/api-key) · [兼容接口与模型](https://ai.google.dev/gemini-api/docs/openai)

- 用 Docker Compose 在本机运行，编辑仓库根目录 `.env`。
- 在 `backend/` 中直接启动，编辑 `backend/.env`。
- 使用隔离或生产发布门禁，编辑发布清单 `config_file` 指向的后端私有文件。

把现有的模型提供商配置更新为下列内容。保存后重新启动对应的后端，容器部署时使用包含 Gemini 客户端的新镜像。

```dotenv
LLM_PROVIDER=gemini
GEMINI_MODEL=gemini-3.8-flash
GEMINI_API_KEY=<你的 Gemini API Key>
AI_ENABLED=true
AI_PROVIDER=system
REPORT_CHAT_MODEL_PROVIDER=system
REPORT_CHAT_MODEL=
```

通用聊天、综合分析、基本面分析和问财报的文本模型调用由 Gemini 承担。行情、财报索引和嵌入沿用各自的数据与配置。应用内的模型请求没有启用 Google Search 工具。财报事实选择请求只提交当前核验事实，正文和引用由应用生成。 [通用模型工厂](../backend/app/llm/factory.py) · [财报事实选择器](../backend/app/llm/report_fact_selector.py)

### 问财报接入 Gemini

按上节设置系统模型后，启用财报检索功能。

```dotenv
ENABLE_REPORT_PDF=true
ENABLE_REPORT_RAG=true
COMPANY_V2_RAG_REPOSITORY_BACKEND=database
```

1. **先让原件和索引可读。** 将后端的 `/tmp/report_pdfs` 和 `/tmp/company_v2_report_pdfs` 挂载到持久存储，保留原件登记路径并检查容器重建后的访问权限。核对 PostgreSQL 中的 `report_chunks` 和 `company_v2_report_rag_chunks`，保持现有嵌入模型与索引维度一致。为 `002428` 的 `2026-09-30` 三季报登记官方 PDF、解析并建索引，确认页面状态为已索引。 [三季报原件](https://static.cninfo.com.cn/finalpage/2026-10-21/1225612953.PDF#page=2)
2. **用真实 Gemini 账号验一次冷请求。** 使用测试账号固定 `report_id`，在请求中传 `force_refresh=true`。确认 Gemini 项目记录了该次调用，响应没有 `REPORT_LLM_TIMEOUT` 或 `REPORT_LLM_SYNTHESIS_FAILED`。核对累计基本 EPS **0.269 元/股**和单季 **0.156 元/股**各自回到正确原表位置。单季经营现金流在原文为空，应继续显示缺失。模型超时时应保留可核验事实并标记部分结果。 [请求字段](../backend/app/routers/report_chat.py) · [本地隔离验收记录](../HKNA/update_report/update_215.md)
3. **再按清单发布。** 在候选就绪接口确认 `report_rag_enabled=true`，为 `report_fixture` 填实际报告 ID、证券和有原件证据的问题。通过真实 Google 登录和证据回读后再切流。Gemini 配置独立于报价、网页搜索和嵌入，实时行情仍由现有行情接口提供。

`/api/v1/llm/test` 与 `/api/v1/llm/test-pro` 只接受管理员调用。两个入口共用 Redis 计数，每账号每分钟 2 次，全局每分钟 10 次。诊断文字最多 512 字符，Redis 无法确认配额时返回 503。

---

## D2-f 私有候选发布门禁

`scripts/deploy_smoke_check.sh` 接收由发布方核准的 JSON 清单，**默认执行零模型的代码部署检查**。部署与模型验收分开；前者通过不等于财报内容验收或报告发布通过。请先在目标隔离环境演练真实 Google 登录、代理切换和回切。当前候选的动态英文仅支持 `off`。

```bash
./scripts/deploy_smoke_check.sh --mode deploy /absolute/path/release-manifest.json
```

清单需要以下字段。各环境保管自己的清单、运行配置和可执行钩子。

| 字段 | 要求 |
| --- | --- |
| `app_env`, `release_id`, `previous_id`, `project`, `previous_project` | 环境为 `staging` 或 `production`。候选与旧服务使用不同项目和实例标识。 |
| `commit`, `previous_commit`, `backend_image`, `frontend_image`, `previous_backend_image`, `previous_frontend_image` | 提交为完整 SHA。镜像使用 `name@sha256:…`。从干净检出构建并传入 `--build-arg DEPLOYMENT_SHA=<commit>`，写入 OCI revision 标签。 |
| `expected_head`, `previous_head` | 候选镜像 Alembic head 与当前数据库版本。首次建库走单独的初始化流程。 |
| `config_file`, `dependency_network`, `private_port` | 运行配置使用绝对路径，写入实际数据库和 Redis 地址。后端连接已有的依赖网络。候选前端只绑定本机端口。 |
| `candidate_url`, `previous_url`, `public_url` | 三个独立 HTTPS origin。先配置私有入口指向候选和旧服务，外部流量仍使用旧服务。私有候选入口转发到对应的本机端口。 |
| `preflight_hook` | 收到清单路径。核对备份和恢复点、旧镜像对扩展后结构的兼容性、干净构建来源、数据网络和代理配置。失败退出非零。 |
| `credential_hook`, `smoke_user_id` | 读取 `SMOKE_ORIGIN`、`SMOKE_GOOGLE_NONCE`、`SMOKE_GOOGLE_CLIENT_ID`。使用批准的独立非管理员账号取得绑定 nonce 的 Google ID token，仅通过 stdout 交给控制器。控制器持候选代理发出的 cookie 完成真实登录。 |
| `smoke_watchlist_symbol` | 生产清单及盘晓候选必须提供，不按 Alembic head 的单个历史值跳过。填写验收账号前四只 A 股自选中的一个六位代码，例如 `000001`。该标的须返回正价格、已知报价来源以及可核验的报价和采集时点。 |
| `proxy_hook` | 参数依次为 `switch` 或 `rollback`、清单绝对路径。实现代理上游的原子切换。`rollback` 可重复执行。失败退出非零。 |
| `gemini_model` | Gemini 候选及生产清单必填，值与容器内的 `GEMINI_MODEL` 和有效财报模型一致，例如 `gemini-3.8-flash`。 |
| `report_fixture` | Gemini 候选必填 `symbol`、`report_id`、`question` 和 `period_end`（`YYYY-MM-DD`）。选择隔离库里已索引的正式财报，问题限定为这份报告的一个可定位事实。 |
| `replay_fixture` | 零模型部署必填。提供验收账号已有已完成轮次的 `session_id`、`client_turn_id`、`assistant_id`（规范 UUID）及 `answer_sha256`、`payload_sha256`。只回读，不新建会话或重发问题。缺少有效旧轮次时在部署、迁移及认证钩子之前停止，不自动生成替代样本。 |
| `report_archive_sha256` | 零模型部署使用 `report_fixture` 时必填。填写已登记 PDF 的 SHA-256；按证券、报告 ID 和哈希地址 GET 原件，核对内容类型、PDF 标识及完整摘要，不触发下载、解析、索引或模型。 |
| `previous_assets`, `candidate_assets` | 生产清单及启用行情探针的盘晓候选必须提供。每组填写入口 JS、Chat 懒加载 JS 和至少一个 CSS 的 `/assets/文件名` 到 SHA-256 映射。摘要取自对应的固定前端镜像。 |

可选字段为 `previous_backend_service`（默认 `candidate-api`，也支持 `backend`）、`migration_timeout`（默认 120 秒）、`observe_seconds`（默认 15 秒）。发布执行用户需拥有 `/var/lock/tradingagents-release.lock` 与权限为 `0700` 的持久目录 `/var/lib/tradingagents-release`。使用同一发布控制机和状态目录续跑。多个控制机共用目标时，发布系统需提供共同互斥和同一持久状态。

零模型门禁按顺序验证旧镜像仍接流及动态英文关闭、核对候选镜像和数据库当前版本、按需运行迁移并核对关键结构、启动私有候选、检查严格就绪、真实 Google 登录及已有轮次/证据回读。版本相同时不启动迁移容器，仍核对迁移前后结构。盘晓首页、自选使用只读数据检查；财报原件在候选、旧服务及切流后的公共入口按哈希回读，失败时回切并再核对原件。迁移后的数据保留在原库。

该模式的 HTTP 传输层只允许列明的只读接口和 Google 登录 POST。聊天、财报提问、翻译、模型诊断和任务创建请求在发送前被拒绝；即使“预期返回 403”也不发送模型诊断请求。三个已核准钩子都收到 `RELEASE_VALIDATION_MODE=deploy` 和 `RELEASE_ALLOW_MODEL_CALLS=false`，须遵守零调用契约；它们仍是受信任的可执行运维程序，需审计固定版本，不能将本机替代测试冒充目标环境模型账本检查。部署不启动财报 worker，不登记或启用报告，也不增加模型额度。

仅在用户主动恢复并明确授权模型预算后，才可执行独立的完整验收入口（**当前暂停决定下不得运行**）：

```bash
./scripts/deploy_smoke_check.sh --mode model-acceptance --allow-model-calls /absolute/path/release-manifest.json
```

`--allow-model-calls` 是执行开关，不授予预算或恢复暂停决定。漏填开关、在部署模式使用该开关均在读取清单/执行钩子前失败。模型模式只验已经部署的同一候选：先核对候选/公共入口身份和固定镜像，再做新轮次、翻译禁用行为、诊断越权拒绝及财报冷请求，保留完整检查；不执行迁移、启动容器、切流或写部署日记。输出明确标为模型冒烟，不是全文报告发布。发布日记绑定部署检查模式，零模型日记不能作为模型验收通过；`--resume` 仅用于部署续跑，不能和模型验收模式组合。旧版含模型的未完发布须用原核准固定控制器及对应授权恢复，不删日记或数据绕过。

在获准的模型模式中，Gemini 候选用普通验收账号确认两个诊断入口均返回 403。然后只发送一次指定财报的冷请求，设置 `force_refresh=true` 和 `use_memory=false`。控制器检查报告 ID、报告期、事实 ID 和数值校验结果，再在固定候选容器中查询该次请求的 PostgreSQL 审计。审计须同时匹配本轮随机挑战值、提交、镜像摘要、Gemini 请求及上游模型 ID，以及一次尝试、一次成功。财报 RAG 或配额关闭、缓存命中、调用记录缺失、错误模型或审计持久化失败均会阻断切流。公开就绪探测不发模型请求；该问财报冷请求也不替代全文分析的 parent、固定七问及独立质量验收。

旧镜像也必须提供可核对的 release ID 和原文模式，且能回读当前轮次与证据。缺少这些能力的运行版本无法作为本门禁的回滚目标。常规探活 `/api/v1/health` 用于诊断，候选门禁使用 `/api/v1/health/ready` 的严格状态。

### 盘晓静态资源与数据任务

切流前把两个固定前端镜像的完整 `/usr/share/nginx/html/assets/` 目录发布到同一只读资源目录。对同名资源比较摘要，摘要不同时阻断发布。私有候选、旧版和公共入口的代理都用该目录解析 `/assets/`，资源不存在时返回 404。HTML 仍由相应版本处理并设置 `Cache-Control: no-cache`。切流、回切和观察期都保留两套资源，门禁会核对清单内的探针摘要。浏览器验收需从切换前已经打开的自选页进入 AI 助理，同时测试新开的标签页。

在隔离环境中为 Compose 提供与发布清单一致的 `RELEASE_*` 变量，`RELEASE_COMMIT` 填完整提交 SHA。以下命令使用同一固定后端镜像。`--status` 只读检查最近采集，`--dry-run` 校验巨潮数据并跳过入库。

```bash
docker compose -f docker-compose.release.yml --profile data-jobs run --rm --no-deps daily-sync --status 7
docker compose -f docker-compose.release.yml --profile data-jobs run --rm --no-deps announcement-sync 688146.SH --dry-run
```

在隔离库完成运行权限、重复执行、失败恢复和告警验收后，登记北京时间收盘后任务并观察五个连续交易日。记录每批交易日、覆盖率、请求量和失败原因。真实认证冒烟账号需预先添加 `smoke_watchlist_symbol`，隔离库需要可回放的 `688146` 官方公告及通过覆盖门槛的近期半导体收盘榜。

指数冒烟以候选读取的上海交易日历为准。只在当日收盘后且接口明确标记当日数据尚未发布时，接受上一交易日的收盘快照。日期超前、核验时间晚于探测时间、早于对应交易日收盘或交易日历无法核对时阻断。自选冒烟要求指定标的有新浪、腾讯或东方财富报价，时间精度达到时间戳，且能核对交易日和采集先后。其他自选允许明确标记的行情降级。

### 迁移后续跑和流量核对

```bash
bash scripts/deploy_smoke_check.sh --resume /absolute/path/release-manifest.json
```

保留原清单和运行配置，先排查候选启动、依赖或认证故障。控制器核对记录的清单、Compose 服务和解析后的运行环境指纹，并复验旧版本公共入口、固定镜像和数据库实际结构。已经提交到预期 head 时只核验结构。只有迁移尚未确认、原 head 与候选不同且原 head 已核对、旧迁移容器已退出时，才可重试迁移。续跑只复用镜像与配置已验证的私有容器，并重新执行就绪、认证和证据回读。该入口使用本控制器写入的检查点。

失败结果会记录 `original`、`hook`、`public` 和 `evidence`。回切钩子返回后，控制器从公共地址进行三次独立的无 Cookie 探测。只有观察一致的旧版本并通过旧版本证据回读，才记录已回切。候选仍接流、混合流量、公共探针失败或旧版本无法回读时，检查点保留为待核对，后续发布会阻断。经授权处理代理后，用原清单显式续跑，先核对旧版本确实接流，再重新走门禁。

### 查看各服务日志

```bash
# 实时跟踪所有服务
docker compose logs -f

# 按服务查看
docker compose logs backend   # FastAPI 启动错误 / DB 连接错误
docker compose logs frontend  # Nginx 访问日志 / 配置错误
docker compose logs migrate   # Alembic 迁移输出（失败时最重要）
docker compose logs redis     # Redis 启动日志

# 只看最近 50 行
docker compose logs --tail=50 backend
```

---

## 下一步（D2 计划）

| 阶段 | 内容 | 优先级 |
|------|------|--------|
| D2-a | HTTPS + 域名：Nginx 接入 Let's Encrypt（Certbot）或托管平台 SSL | 高 |
| D2-b | Alembic 迁移：替换 `create_all`，建立 migration history | ✅ D2-c 已完成 |
| D2-c | Alembic `migrate` service + 生产启动流程收口 | ✅ D2-d 已完成 |
| D2-e | 静态审计（nginx `^~`、Dockerfile alembic 复制）| ✅ D2-e 已完成 |
| D2-f | 一键验证脚本 `scripts/deploy_smoke_check.sh` | ✅ D2-f 已完成（待 Docker 环境执行） |
| D2-g | CI/CD：GitHub Actions `docker compose build + push` | 中 |
| D2-h | 云主机部署：阿里云 / 腾讯云 ECS，或 Railway / Render | 中 |
| D2-i | Redis persistence：AOF 持久化，防止容器重启后缓存完全冷启动 | 低 |
| D2-j | 多 worker / 水平扩缩：uvicorn workers 或 Kubernetes replica | 低 |
