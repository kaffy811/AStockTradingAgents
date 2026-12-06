---
目前完成的工作汇总：

已完成

1. Gemini 系统模型
- 文本模型工厂默认使用 `gemini-3.8-flash`。通用聊天、综合分析、基本面分析和多 Agent 汇总均通过已配置的模型入口。Gemini 客户端支持同步、异步和流式调用，使用 Google 的固定 HTTPS 入口，限制超时并关闭 SDK 自动重试。流式接口只交付答案片段，拒绝截断、空白或被拦截的结果。
- 问财报默认继承系统模型，使用有时限的 JSON 请求选择核验事实。数值、原文引用和证据仍由应用校验并渲染。实时行情和财报嵌入使用既有数据入口。

2. 本机私有配置与部署文档
- 已把项目根 `.env` 和 `backend/.env` 的模型提供商改为 Gemini，在两处第 11 行准备 `GEMINI_API_KEY`。两个文件均受 Git 忽略。示例配置、README 和部署指南已同步。
- 本机 Compose 从仓库根 `.env` 读取配置。直接在 `backend` 启动时读取 `backend/.env`。隔离或生产发布使用清单 `config_file` 指向的私有配置。

3. 验证
- 在临时 PostgreSQL 环境中通过 188 项后端定向回归。Gemini 传输层通过替代 HTTP 响应覆盖缺密钥、鉴权失败、流式结束、截断，以及分析和财报模型路由。已分别从仓库根和 `backend` 验证模型配置解析。
- 真实 Gemini 调用待填入密钥后验证，生产服务尚未部署本轮改动。

---
下一步：你需要操作

第一步：在 [Google AI Studio](https://aistudio.google.com/apikey) 创建 Gemini API Key，按启动方式填入 `.env` 或 `backend/.env` 的 `GEMINI_API_KEY=`。

第二步：重启本机后端。用登录后的模型检查接口 `/api/v1/llm/test` 验证返回的模型 ID，再用真实财报冷请求核对引用。

第三步：构建隔离候选后，将相同的模型配置写入发布清单 `config_file` 所指文件。按 `docs/deployment_docker.md` 的 Gemini 与财报验收步骤完成真实调用验证。
---
