---
目前完成的工作汇总：

已完成

1. **R10-C01 · 默认 Company V2 接入独立问财报**
   - 在 Company V2 的财务模块下方接入现有 `ReportChatPanel`，沿用股票代码、认证、按股票保存的会话和 `POST /api/v1/stock/{code}/report-chat`。面板按市场与股票重新挂载，避免切换股票时沿用前一只股票的界面回答。
   - 问财报入口独立于历史财务请求。缺少索引时，面板的操作建议可打开并滚动到现有 V2 报告文件模块。默认 Company V2 分支和旧版切换都通过验证。 [V2 入口](../../frontend/src/views/CompanyV2View.vue#L170) · [复用组件](../../frontend/src/components/fundamentals/ReportChatPanel.vue) · [第十轮收尾复验](../../docs/reviews/chatbot_review_2026-11-09_r10_recheck.md)

2. **默认生产构建的本地 Chrome 验证**
   - Chrome 157.0.8103.38 访问无查询参数的 `/stocks/CN/600519`，点击“公司”后在 Company V2 中直接提问。确认请求带原有股票会话，显示扣非基本 EPS **36.17 元/股**，并可展开原件引用。HTTP 返回证据坐标为 PDF 第 5 页、布局提取第 29 行第 1 列。 [正式半年报第 5 页](https://static.cninfo.com.cn/finalpage/2025-08-13/1224462930.PDF#page=5)
   - 验证了 390 px 移动视口内的面板布局、无索引时打开报告文件、旧版入口、主 Chat SSE 及断线重试。另以无会话 API 请求命中一次旧缓存，返回原件事实，伪造金额未进入响应。浏览器使用正式 PDF、实际 HTTP 与 SSE，认证、数据库、检索、缓存和模型使用隔离替代件。

3. **回归结果与使用范围**
   - 前端定向 11 个文件 **136 项通过**，生产构建通过。全量前端 **842 项通过、1 项失败**。失败为行情工具摘要从“当前价 1212.1”变为“完成”，恢复本次修改前的两个文件后单独复跑仍复现。 [失败断言](../../frontend/src/tests/chatCommitReactivity.test.js#L231)
   - 后端复跑 58 个文件 **1,131 项通过、5 项环境用例跳过**。上轮验收的 23 个文件指纹一致。当前仍限于人工核对的个人研究。目标部署浏览器、真实模型对抗、部署负载和供应商时点证据仍待验收。
   - 候选工作树基线为 `release/demo-staging@e457475`。下列指纹覆盖本轮两个修改文件和三个入口依赖文件。

```text
b5fe3ab991f828bfc98f1cf5bd44e6bcfe0ac6152cc6ec1604783f6d476d2937  frontend/src/views/CompanyV2View.vue
88c70d82c19c6c7358e3fc6e2e56764d0878475f6e354eaf6f4973d925f2459a  frontend/src/tests/companyPageDeadline.test.js
05a3b4e39b2293792f7fe194d430755784f84a854d751b03bf02d12b65e9869b  frontend/.env.production
00248a6228c1f2e4eb7927796fb1543be50fcdacb3612a5802f33f55de045eac  frontend/src/views/StockDetailView.vue
7d609634a85b6595de98b2a689ecd9121a6373a376a0bd81a7b9c82fd99ea430  frontend/src/components/fundamentals/ReportChatPanel.vue
```

---
下一步：你需要操作

第一步：在仓库根目录运行入口回归与默认生产构建。

```bash
cd frontend
npm test -- src/tests/companyPageDeadline.test.js src/tests/companyV2PerformanceBehavior.test.js
npm run build
```

第二步：在目标隔离部署访问 `/stocks/CN/600519`，使用正式登录点击“公司”，提交“2025 年半年报扣除非经常性损益后的基本每股收益是多少”，核对 36.17 元/股及引用。用同一候选和独立测试模型凭据复验恶意检索、旧缓存和主 Chat SSE，再记录目标部署的并发负载与供应商时点。
