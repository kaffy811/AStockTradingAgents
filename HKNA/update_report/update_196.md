---
目前完成的工作汇总：

已完成

1. **第一轮 · 流式交互止损**
   - 用实际主 Chat 页面固化空流与只收进度的两条回归。两条在修改前均失败。主 Chat 每次提交只走一次 SSE。收到可信的答案终态才显示已完成，收到不完整正文、断流或超时会显示未完成，已提交的结果可通过重新打开会话读取。
   - 停止按钮中断当前流，并显示“已停止接收”。如果服务端已经提交，重新打开会话仍可看到已保存的消息。会话打开失败保留草稿并提供重试入口。主 Chat 已移除隐式演示。显式 JSON 调用通过兼容测试。 [发送与终止逻辑](../../frontend/src/views/ChatCopilotView.vue#L568) · [页面回归](../../frontend/src/tests/chatRound1Interaction.test.js)

2. **确认、取消和恢复**
   - 点击取消调用现有确认接口并发送 `confirmed: false`。卡片先展示状态核对，按服务端返回的已确认、失败、过期或取消状态显示。409、响应丢失或返回未知状态时，通过会话 GET 读取已持久化状态。GET 也失败时，卡片提供只读刷新。
   - 停止生成与取消待确认动作分别处理。恢复的待确认卡片仍可提交，编辑时涉及的待确认动作由同一个取消流程处理。 [确认处理](../../frontend/src/views/ChatCopilotView.vue#L852) · [卡片状态](../../frontend/src/components/chat/ChatConfirmationCard.vue)

```mermaid
flowchart TD
    A[用户发送] --> B[发起一次 SSE]
    B --> C{收到可信终态}
    C -->|完整答案或服务端终态| D[按返回状态展示]
    C -->|空流、进度后断流或超时| E[显示未完成，重新打开会话读取]
    B -->|用户停止| F[中断接收]
    G[确认或取消动作] --> H[调用现有确认接口]
    H -->|明确返回| I[按服务端状态更新卡片]
    H -->|冲突或响应不明| J[只读查询会话状态]
```

3. **独立本地验收**
   - Chrome 157.0.8103.38 运行默认生产构建，使用实际 FastAPI HTTP/SSE 路由和替代数据库、编排、认证。等待 SSE 服务端提交后，向浏览器分别返回空流和单一进度帧。每组 SSE 执行 1 次、同步执行 0 次、提交用户及助手消息各 1 条。两组均显示未完成，刷新读回已提交正文。
   - 401、403、429、503 保留错误状态且零自动同步 POST。停止中断了服务端的受控执行，未提交助手正文。会话创建 503 后草稿仍在，重试打开会话未自动发送消息。取消、失败、过期和响应丢失在刷新后与服务端状态一致。确认与取消竞争只有一个获胜，另一请求收到 409，页面通过 GET 恢复。该并发使用替代数据库的锁，真实 PostgreSQL 竞争与事务归第二轮验收。
   - 前端定向 **131 项通过**，含本轮新增 18 项。全量 **860 项通过、1 项失败**，沿用此前已在修改前独立复现的行情工具摘要断言。后端定向 **188 项通过、2 项环境用例跳过**，覆盖接口兼容与更新后的前端协议约定。生产构建通过。 [全量测试失败断言](../../frontend/src/tests/chatCommitReactivity.test.js#L231) · [第一轮验收条件](../docs/suggestion/suggest12.md#7-三轮开发计划)
   - 候选基线为 `release/demo-staging@e457475`，以下为本轮文件指纹。

```text
2ab9b94a37b8977abf364da1db0813d7d7d17304387a460946ad463fba6ab340  frontend/src/views/ChatCopilotView.vue
5fc5d6258b3ec1ad0f8c165db496d6fa6f3bfc490ba9ef640ec32bc6df30cce2  frontend/src/api/chat.js
4161333c1dc3c2d74bd4fc42493dc6ce9f021839fe62383856695e395b36d0b0  frontend/src/components/chat/ChatConfirmationCard.vue
b3abba428b8b27137f66e32403ff9d8c9edb35a444db8ffb59865030cd845038  frontend/src/components/chat/ChatMessageList.vue
e0239c56b93376a53cf59b8fe2f9fae72ab82ddcfe8db50ca35ff95654008dff  frontend/src/components/chat/ChatThinkingMiniPanel.vue
b80336a8890200a8c5d8bb092e5a5a3cd7dc5574d4f2119d4876756a1eadcd84  frontend/src/locales/en-US.js
74ef4a8baa7ebb12a814f7d0ea3b825d2f5bd9db41739b1f0e84d51ae9859793  frontend/src/locales/zh-CN.js
54b698b201af7b5894ddb423f51faf1dbd415d530acaba5502ff8062148d8e01  frontend/src/tests/chatRound1Interaction.test.js
f5853de3875669855beb7de343b1a53f3ad698da0c2075d735f6fcdf2fdd46b3  backend/tests/test_c13_frontend_stream_contract.py
```

---
下一步：你需要操作

第一步：在仓库根目录运行页面回归和生产构建，按两种断流场景独立验收第一轮。

```bash
npm --prefix frontend test -- src/tests/chatRound1Interaction.test.js
npm --prefix frontend run build
```

第二步：第一轮验收后按计划冻结 `client_turn_id`、两次短事务和状态查询契约。第二轮在真实 PostgreSQL 验证双 worker、提交后丢响应、回滚及跨账号隔离。目标环境验收继续作为对外放行条件。
