---
目前完成的工作汇总：

已完成

1. 固定 Gemini 候选
- 从固定基线 `fd942a42820e` 建立干净提交 `07d982d875865e2f479039555fea8c3ebb028b73`。后端镜像沿用基线依赖与模型文件，应用层取自该提交。前端从同一提交构建。
- 后端镜像为 `tradingagents-backend@sha256:3338bfc04300cbf5416865807df278dcc9c553c4bb38e434e2d7cc38d3c03628`。前端镜像为 `tradingagents-frontend@sha256:f05df73f1221f6dbe2bd41d22501039116e7a15eb61535945f1169d757bbb296`。
- 本机隔离清单 `/private/tmp/ta-gemini-fixed.4NVjN2/local-release-manifest.json` 的 SHA-256 为 `b7efe82e7ef0928f28b663d36cd7c2e814a9a6d8b08f8b48be17f715da05cc81`。

2. 同一清单的本机 Docker 验证
- 候选镜像在临时 PostgreSQL 完成迁移至 `y3z4a5b6c7d8`。容器镜像摘要、提交标签、前端资源摘要与清单匹配，就绪接口报告 `report_rag_enabled=true`。
- 本机签发的隔离普通账号可通过 `/auth/me`，两个诊断入口均返回 403。首次演练在账号邮箱格式校验处停止。修正测试邮箱后，以相同镜像和清单摘要复跑。
- 云南锗业财报 `42428` 索引含 18 个片段。一次真实冷请求返回报告期末 `2026-09-30` 的累计基本 EPS 0.269 元/股，证据定位原文第 2 页。候选容器内的核验程序从 PostgreSQL 确认 `gemini-3.8-flash` 一次尝试、一次成功，请求 ID 为 `fe6032757c3c4daca62f2b0396f0eeb3`。
- 同一提交通过 200 项后端定向测试及 872 项前端全量测试。日志在 `/private/tmp/ta-gemini-fixed.4NVjN2/rehearsal.log`。
- 公开就绪接口当前报告 `baseline-fd942a42820e` 和 `report_rag_enabled=false`。目标环境真实 Google 登录与代理切换仍待验收。

---
下一步：你需要操作

第一步：本机复跑可使用 `/Users/kaffy/Documents/TradingAgents/backend/.venv/bin/python /private/tmp/ta-gemini-fixed.4NVjN2/rehearse.py --key-file /Users/kaffy/Documents/TradingAgents/backend/.env`。每次运行创建临时 Docker 环境，并发出一次财报冷请求。

第二步：在目标环境核对相同的镜像摘要，配置目标 HTTPS 入口、发布钩子及真实测试账号，再复验财报审计和诊断权限。

第三步：完成目标代理切流回切与其余放行条件后，再决定生产上线。
---
