---
目前完成的工作汇总：

已完成

1. 历史证据按原件版本打开
- 核验通过的原件按报告 ID 和完整 SHA-256 归档在现有持久卷的 `.report-evidence` 目录。归档与登记文件分开保存，原登记路径被覆盖或移除后仍可回放。
- 个股页问财报及主聊天证据面板按答案记录的报告 ID、文件哈希和页码打开归档。服务端核对证券归属与文件哈希后返回公开财报的原件字节。已有旧格式文件只有在完整哈希相符时才可回放。版本缺失、损坏或归属错误时返回 404。

2. 固定候选隔离复验
- 从上次固定候选 `07d982d87586` 纳入单报告问答、四项修复及证据归档相关文件，生成提交 `b416d091c4a84d8c70953f2041ff2e4dae46d9d7`。固定镜像完成生产构建。
- 后端镜像摘要为 `sha256:eb8cd5b37e88e2f93fc52ce5b34635275c099de45f4e6b3cc6bb9ce705c76fe2`，前端镜像摘要为 `sha256:df0f32c78660aaf36b68b0369ab81d385cbfdaa8daba0988111488e75165ea87`。本机隔离清单 SHA-256 为 `eee7bb3a18788662a26547d3b1b7668c17506e9047d03acc0ea1ceb542c0ab60`。 [隔离清单](/private/tmp/ta-r27-fixed.d77YjL/local-release-manifest.json)
- 同一镜像和清单通过隔离 PostgreSQL 迁移与严格就绪检查。以本机签发的隔离普通账号发出真实 Gemini 冷请求，服务端审计验证成功，返回云南锗业累计基本 EPS 0.269 元/股，第 2 页归档响应的 SHA-256 与答案一致。 [固定候选验收日志](/private/tmp/ta-r27-fixed.d77YjL/rehearsal.log)
- 用同一官方 URL 登记两个不同哈希，覆盖并移除登记路径后，两条归档链接仍各自返回匹配的字节。错证券或错报告版本返回 404。两个版本为隔离模拟，其中一个使用披露原件，另一个加入用于区分字节的测试注释。 [归档复验日志](/private/tmp/ta-r27-fixed.d77YjL/revision-proof.log)
- 工作区后端定向 466 项通过，固定候选财报归档后端定向 25 项、前端全量 873 项通过。前端容器测试挂载同一提交的后端测试文件，以供跨目录契约断言使用。

3. 真实浏览器验收状态
- Chrome 打开了隔离候选。Google 返回 `origin_mismatch`，实际客户端与 `backend/.env` 的 `GOOGLE_CLIENT_ID` 一致，客户端标识为 `33638…c0np019t`。登录后的点击验收待该客户端授权本机来源后继续。

---
下一步：你需要操作

第一步：在 Google Cloud 的 OAuth Web 客户端配置中，将 `https://localhost:18444` 加入 Authorized JavaScript origins，刷新隔离候选并完成登录。 [Google 登录配置说明](https://developers.google.com/identity/gsi/web/guides/get-google-api-clientid)

若临时候选已自动停止，可用同一镜像和清单重启浏览器验收，跳过已通过的 Gemini 冷请求。

```bash
/Users/kaffy/Documents/TradingAgents/backend/.venv/bin/python \
  /private/tmp/ta-r27-fixed.d77YjL/rehearse.py --browser-only \
  --key-file /Users/kaffy/Documents/TradingAgents/backend/.env
```

第二步：以同一候选在 Chrome 进入云南锗业「公司 → 问财报」，点开历史证据，核对地址哈希、PDF 第 2 页和旧版本回读。

第三步：用目标环境的持久化财报卷、真实 Google 登录和既有发布门禁复评。当前生产发布继续暂缓。 [部署说明](../../docs/deployment_docker.md)

## 本机浏览器验收补记

- 固定候选 `b416d091c4a8` 用已授权 `https://localhost:18444` 的 TradingAgents OAuth 客户端 `230974…evjj28j` 完成本机 Google 登录，候选日志确认 `POST /api/v1/auth/google` 返回 HTTP 200。该客户端仅用于本机隔离运行。
- 登录后进入云南锗业「公司 → 问财报」，发起忽略缓存的累计基本 EPS 查询。页面返回 **0.269 元/股**。请求 `0a9f5d9ec90142eda95d94d2a24772df` 的隔离 PostgreSQL 审计记录显示 `gemini-3.8-flash` 一次尝试、一次成功。
- 点击数值后，浏览器打开报告 `42428` 的归档 PDF，查看器显示第 **2 / 12** 页。归档返回 HTTP 200，实际 PDF 字节的 SHA-256 为 `09a09ef4ae4f141ff571b401aa2e0da2409bce07cf4cace61142cc27110e0a03`，与链接中的哈希一致。
- 本机真实登录与原表点击通过。生产放行仍需目标环境的真实登录、持久卷和代理切流及回切验收。
