---
目前完成的工作汇总

已完成

1. 重新评审固定候选
- 核对 `b416d091c4a84d8c70953f2041ff2e4dae46d9d7` 与当前应用文件一致。后端定向 330 项、前端 873 项及生产构建通过。

2. 阿里云部署和流量接管
- 发布 `gemini-b416d091c4a8`，数据库 `y3z4a5b6c7d8`，严格就绪通过。生产系统模型切换为 `gemini-3.8-flash`，财报 PDF 和 RAG 已启用。
- 用现网依赖层组装增量镜像。私有检查中修复静态文件权限后再切流，原数据库、Redis、Google 登录和签名配置通过一致性核对。上一版镜像和配置保留用于回切。

3. 财报持久化和真实问答
- 配置两处持久化 PDF 目录。将云南锗业正式三季报登记为生产报告 `368`，建立 18 个索引片段。
- 用户完成线上 Google 登录后，浏览器累计 EPS 冷请求返回 0.269 元/股。生产审计确认 Gemini 一次尝试、一次成功。点击原表打开归档 PDF 第 2 页，字节指纹与答案一致。
- 单季 EPS 的模型调用收到上游 HTTP 503，以原件事实 0.156 元/股回退。单季经营现金流按未披露返回，该问法零模型调用。历史聊天证据抽查 3 条通过。

4. 固定源码保存
- 经用户明确授权，将同一候选推送至 `kaffy811/AStockTradingAgents` 的 `codex/gemini-production-b416d091c4a8` 分支。
- 线上镜像摘要、验证边界和配置路径见 [生产复评 27](../docs/suggestion/suggest27.md)。

---
下一步：你需要操作

第一步：刷新 [线上站点](https://aastock.cloud/stocks/CN/002428)，进入公司页的问财报，选择已索引三季报并查看数值后的原表链接。

第二步：需要核对运行状态时，在服务器执行以下只读检查。

```bash
curl -fsS https://aastock.cloud/api/v1/health/ready
docker ps --filter name=aastock-mvp
```

第三步：若需切回上一版应用，在服务器执行以下命令。持久化报告和数据库数据保留在原位置。

```bash
cd /opt/tradingagents
docker compose -p aastock-mvp --env-file .env.staging.local \
  -f docker-compose.yml \
  -f docker-compose.staging.yml \
  -f docker-compose.mvp-server.yml \
  -f docker-compose.release-184.yml \
  -f docker-compose.baseline-3f1c411bcad5.yml \
  -f docker-compose.baseline-d9f3a4facb3b.yml \
  -f docker-compose.assets-fd942a42820e.yml \
  -f docker-compose.baseline-fd942a42820e.yml \
  -f docker-compose.assets-b416d091c4a8.yml \
  up -d --no-deps --no-build --pull never backend frontend
curl -fsS https://aastock.cloud/api/v1/health
```
