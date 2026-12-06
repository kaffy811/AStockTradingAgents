---
目前完成的工作汇总：

已完成

1. **第二轮 · 唯一登记与统一提交**
   - 新增 `chat_turns`，在 PostgreSQL 对用户、会话和 `client_turn_id` 建立唯一约束。发送时校验归属，按正文和输出语言生成指纹。同键同请求只允许一次执行，正在运行返回状态，同键异请求返回 409。无键的既有 JSON 和 SSE 客户端由服务端分配键。
   - SSE 和 JSON 共用一个轮次服务。首个事务登记轮次及用户消息，编排在写事务之外执行，最终事务共同提交助手消息、证据、适用的上下文及轮次终态。SSE 根据已提交结果发送正文、卡片与确认。提交应答不明确时重新读取持久状态。
   - 读状态按会话和账号隔离，返回 `Cache-Control: no-store`。已过截止时间的轮次在只读查询中视为中断，下一次同键请求可持久化中断并推进版本，仍不能再次占用。状态读取和会话回读核验证据与正文指纹。 [轮次服务](../../backend/app/services/chat_turn_service.py) · [状态接口](../../backend/app/routers/chat.py#L203) · [SSE 适配](../../backend/app/agents/chat_streaming.py#L150)

2. **S13-01、S13-02、S13-03 · 原轮次恢复与统一展示**
   - 浏览器保留发送时的键和请求内容。空流或只收到进度后先查原轮次，运行中有限轮询。「恢复原轮次」只读查询，「重新生成」才分配新键。后端返回明确的轮次未登记时，只有识别到新协议且生产构建开启 `VITE_CHAT_TURN_RESEND=true` 才提供「发送原轮次」，操作仍需用户主动点击。
   - 同一已提交结果的失败状态在 SSE、JSON、状态查询和会话回读中一致。行情工具进度断言现核对通用完成状态及无行情数字。行情数值继续按已校验正文和证据核对。 [浏览器恢复](../../frontend/src/views/ChatCopilotView.vue#L1180) · [前端回归](../../frontend/src/tests/chatRound1Interaction.test.js)

```mermaid
flowchart TD
    A[SSE 或 JSON] --> B[短事务登记轮次和用户消息]
    B -->|占用成功| C[执行原编排]
    B -->|同键已存在| Q[读取原轮次]
    C --> D[短事务提交助手、证据、上下文与终态]
    D --> E[按协议发布同一已提交结果]
    Q --> E
    F[断流或手动恢复] --> Q
    G[明确重新生成] -->|新键| A
```

3. **本地隔离验收**
   - 两个独立 Uvicorn 进程连接同一临时 PostgreSQL。SSE 占用期间，另一进程的同键 JSON 请求返回 202。完成后 JSON 重放与状态查询使用同一组消息 ID，数据库计数只有一次编排。强制终止占用进程后，在测试库推进截止时间，另一进程读到中断，同键仍无法执行。
   - Chrome 157.0.8103.38 使用默认生产构建。提交后丢失全部事件和只保留进度的场景均恢复原答案，恢复过程无额外执行。显式重新生成产生新键，失败答案刷新后仍显示失败。停止接收触发实际 SSE 断开，数据库轮次收敛为中断且无助手结果。
   - 隔离 PostgreSQL 套件 **78 项通过**。覆盖首事务和最终事务回滚、提交应答丢失、证据篡改、不同键与同键冲突、软删、迟到提交、上下文版本冲突和确认／取消竞争。迁移在真实隔离库完成降级、升级并保留旧消息，离线升降级也通过，唯一 head 为 `v0w1x2y3z4a5`。 [真实库测试](../../backend/tests/test_chat_round2_turns.py)
   - 前端全量 **865 项通过**，后端定向 **368 项通过、5 项环境用例跳过**，生产构建通过。隔离双进程使用替代认证及编排，目标代理、真实模型、供应商成本和目标负载仍待验收。当前使用范围限于人工核对的个人研究。 [第二轮契约](../docs/suggestion/suggest13.md)
   - 候选基线为 `release/demo-staging@e457475`。以下指纹覆盖本轮实现和配套回归。

```text
0694231150c46cf0dad8bc04d761575f30c3711db6f2fc33a49f97a0c5cda653  backend/alembic/versions/2026_11_09_0001_chat_turns.py
068d2577f4c4a2be654f178da1a83aa48f8c9a3b9143189c7ec3effda20bfc08  backend/app/agents/chat_streaming.py
a5d92da7b39b1d4aa145506a34daf2873d6a10c900defd5f27d393e3cc21f289  backend/app/models/chat.py
62e7d12f712eb1c4acc35b4ddf68eab4e4e7d57a0b586f89bbd2fe6f8a797ede  backend/app/routers/chat.py
cf6f57bf6e906a02139b00dd21b07a67f387005767d8e0f6ccda9198627ce10c  backend/app/services/chat_evidence.py
6a99fadf9467be53ea72184acffd33975b8f7c4723eb6380eb8db03a398c512d  backend/app/services/chat_service.py
e2ff86a3ee5ffe61a0a36e446b113f6a6e659eff4c2a3523b90f84b1d882a48d  backend/app/services/chat_turn_service.py
5f94ad2b52c8fa7470f05c01c66ec699c30b2e6c189d7912a8914f3d5bb3de69  backend/tests/stream_turn_harness.py
699f5511615a160d10b80e0f5097f4be1dfa26191ef1b21a348cadcf7aaaab2b  backend/tests/test_c13_streaming_api.py
3b0b2e066dca0df7cc68833bc6d864f123e0d6f4aa8875fbe638ca184f0475ab  backend/tests/test_c13_streaming_events.py
2d4c21def3cc5702242699409ec3c740385aff87aa560520b3f3f42e5a672553  backend/tests/test_c13_streaming_persistence.py
bbf0f563040f752b9fac9a853e90ec1fbdc877c3dfefac821f86f243fdb5ee94  backend/tests/test_c13b_stream_dedup.py
fa7a92ceebd94afc536b34a56426f978e94265b9125955bfccc08c2f1a4b01ac  backend/tests/test_c25_streaming_fallback_and_universal_tools.py
5be487bb570daa43e7822c94b9dab2b1246c3520c1bb5b26e89674d3f4752a24  backend/tests/test_c303_transaction_safety.py
12eaf597049e2cb999aa8459ea74a4b95316281b7864281a28dff7c30e25a810  backend/tests/test_c3211_memory_llm.py
dcd33ae6f1e79737aa0c6f3efc9683aaded156be906f534ce0c710aa960c7dc6  backend/tests/test_chat_review_hardening.py
45b7f3d05bd1955dd7ac38f498d548ed6ea6272e0648eeb7345e5547f6b0ff94  backend/tests/test_chat_review_r2.py
adf9133064de7c53ec6a995e918f9703ebe5f9fad1de97da68ae443ba09ed8e7  backend/tests/test_chat_review_r3.py
6bae9d25ede99944d77c049b2422fbe4eca8c624a5325bababa7a27c522b4183  backend/tests/test_chat_review_r5.py
282bec382469f095d04e78eb976e285f007f9fba6421d912f6e5935ef8720fff  backend/tests/test_chat_review_r7.py
15a430ed684bfbc14d7c51fbd6a5a4bc2ab8454643287c8300dc9c9c164450ad  backend/tests/test_chat_review_r8.py
6a9acaac58ab3c640fd2c02b1b036189105e5a18cc0d2e3c50744404deb6a386  backend/tests/test_chat_review_r10.py
736c83b88a6c93164f7cebd44b29c4f996df93d5c4eec5df300d6e1ce65354f8  backend/tests/test_chat_round2_turns.py
e050ac920bf6ec42dbad4c9fb36746f670d20ea7acf184cbc161da8b69b7b736  frontend/src/api/chat.js
d3fe6eb7d5152fbd23034cce8f3c75d2030fc6e23ad843fa27d77518b2c7b715  frontend/src/components/chat/ChatMessageList.vue
63b48dde87042918082ba42cc2baa1101c798b42eacc1e9cbd8bba16e3011c11  frontend/src/components/chat/ChatResearchStatusCard.vue
bb5ca2cd939f1939e879769b342cf1b87297ce5f8fac7e278508324a26c10428  frontend/src/locales/en-US.js
7b3a036ff1d59b2f03d5109fc725c40f3cf21b515b5e1a3d748a2568cf74c490  frontend/src/locales/zh-CN.js
e9248b7f7e969b49a678067ff3c39b56e553fb8357f96663e41d0231384b1f6b  frontend/src/tests/chatC3214Compare.test.js
f06d44b0120e2b93488808bc778523136d3f598a80e307478d30467857c812f6  frontend/src/tests/chatCommitReactivity.test.js
37b3818080174964e9a09ef61343517c3153cea1ee09e2196900f24a44dfa075  frontend/src/tests/chatRound1Interaction.test.js
236731e736fc1f4dd486dee96e387586c413a9cb3f7a8e9ed3cb607b439b5c38  frontend/src/tests/researchFulfillment.test.js
e0940d175159b0cd63271dcf04e263106948e9abdd76adab32b6ef8ee4fe039f  frontend/src/views/ChatCopilotView.vue
```

---
下一步：你需要操作

第一步：用私有 PostgreSQL 套接字配置 `TRADING_CHAT_TEST_PG_URL`，从仓库根目录运行第二轮真实库回归和前端全量。

```bash
backend/.venv/bin/python -m pytest -q backend/tests/test_chat_round2_turns.py backend/tests/test_chat_review_r7.py backend/tests/test_chat_review_r8.py backend/tests/test_chat_review_r10.py
npm --prefix frontend test
npm --prefix frontend run build
```

第二步：滚动部署时先迁移至 `v0w1x2y3z4a5`，再核验全部后端实例均支持轮次查询及唯一登记，最后按需开启前端的显式同键恢复发送。回退时先关闭该前端构建开关，保留登记表和已提交消息。

第三步：第二轮独立验收通过后，按原计划进入第三轮路由与影子调度收敛。目标环境放行仍以实际登录、代理断流、负载、真实模型及供应商证据为准。
