---
目前完成的工作汇总：

已完成

1. 动态英文翻译改为逐条结果和后台任务
- 文件：`backend/app/services/english_translation_service.py`、`english_localization_service.py`、`backend/app/routers/localization.py`。
- 修复一条校验失败导致整批成功译文也被丢弃的问题；成功项立即缓存，失败项单独返回错误。
- 接口返回 `ready / pending / failed`，后台执行模型调用，前端自动轮询；不再把模型执行绑定到原来的 25 秒 HTTP 超时。
- 后端模型并发限制为每进程 2 个调用、256 条在途文本，同一账号和内容在同一进程去重。常规每批最多 4 条，失败重试按单条执行。

2. 加入数字与标识符保护、明确的失败分类
- 数字、常见 ISO 日期/时间、证券代码、指标标识符、URL、模板占位符先替换为唯一标记，译文逐个验证后恢复原值。
- 保留数字事实、中文残留和 URL/占位符校验；不重算数据或覆盖原始报告。
- 分类记录超时、限流、服务异常、供应商配置错误、输出校验失败与队列繁忙。校验错误包含原因枚举；不记录源正文或凭据。

3. 增加数据库译文缓存
- 新增 `backend/app/models/english_translation.py` 和迁移 `2026_10_27_0001_english_translations.py`，并注册 ORM 模型。
- 新表 `english_translations` 保存通过校验的英文译文；键为“账号＋原文＋语言＋版本”的 SHA-256，当前版本 `en-v2`。
- 刷新页面和重启服务可以复用已保存译文；账号缓存隔离，原文变动自动使用新键。
- 缓存访问失败时继续提供实时翻译，并记录降级状态。降级期间译文仅在内存。

4. 前端实时翻译、自动重试和导出
- 文件：`frontend/src/utils/englishPresentation.js`、`EnglishTranslationNotice.vue`、`frontend/src/stores/auth.js`。
- 按条显示已完成译文；仅对失败项退避重试两次，支持手动重试。长文本按约 1800 字符切分。
- 鉴权过期提供对应英文提示；登出、接收新登录会话、切出英文模式会清理在途请求和缓存，忽略迟到响应。
- 导出复用相同调度器并等待需要的真实译文，失败时不下载占位文字。

5. 新闻预翻译和单条恢复入口
- 文件：`backend/app/routers/stocks.py`、`frontend/src/api/stocks.js`、`NewsTimelinePanel.vue`、新增 `LocalizedText.vue`。
- 英文新闻请求会后台预翻译前 6 条适合长度的标题、摘要和来源，原始新闻响应保持不变；中文请求不触发该任务。
- 其余新闻接近可视区域后按需翻译，失败时可以单条重试或主动查看原文。原文按文本渲染。
- 技术面解读沿用本地英文模板，并验证整张技术卡片可在不请求模型的情况下渲染英文。

6. 测试、构建与文档
- 前端全量测试：81 个文件，837 项通过。
- 后端相关回归：103 项通过，覆盖翻译服务、接口鉴权、新闻预翻译、缓存复用、任务去重、数字保护、市场接口与报告行为。
- `npm run build` 通过；现有大资源块提示仍存在。
- 新增迁移的 PostgreSQL 离线 SQL 生成通过；`git diff --check` 通过。
- 已更新 `docs/i18n_implementation_notes.md`，说明接口、缓存、重试、部署与实现边界。
- 本次未执行线上数据库迁移、未部署线上服务、未调用真实付费模型；真实供应商延迟与金融译文语义质量仍需部署后验收。
- 后台任务为进程内任务，已完成译文持久化到 PostgreSQL。重启后未完成内容会按需重提；多 worker 未命中缓存时仍可能重复翻译。本次未加入独立队列或全库历史新闻回填。

---
下一步：你需要操作

第一步：在目标后端环境应用数据库迁移。

```sh
cd /Users/kaffy/Documents/TradingAgents/backend
.venv/bin/python -m alembic upgrade head
```

新增版本为 `t8u9v0w1x2y3`，前一个版本为 `s7t8u9v0w1x2`。如果通过容器部署，请在对应后端容器内执行相同的 Alembic 升级。无需新增翻译供应商密钥，继续使用现有可用的 LLM 配置。

第二步：按现有启动方式重启后端；本地开发示例（先停止原后端进程）。

```sh
cd /Users/kaffy/Documents/TradingAgents/backend
.venv/bin/python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

第三步：更新前端。生产环境构建并部署 `frontend/dist`；本地开发环境重启原来的 Vite 服务。

```sh
cd /Users/kaffy/Documents/TradingAgents/frontend
npm run build
```

本地开发使用：

```sh
cd /Users/kaffy/Documents/TradingAgents/frontend
npm run dev
```

第四步：强制刷新浏览器并用英文账户验收。
- 技术面卡片应直接显示英文模板和指标数值。
- 新闻应从 Translating… 逐条变为英文；刷新后复用已有译文。
- 暂时断网恢复后应能重试；失败项应提供单条恢复和查看原文。
- 导出内容应为真实英文译文，数字、日期、代码与原文一致。
- 供应商异常时查看后端 `english_translation_*` 日志中的错误分类；不应通过放宽财务事实校验来消除错误。
