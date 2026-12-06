# 回复界面与分析暂停入口修复

固定源码：`32c425c0aed807f983ee8542f71c9ab40f511f96`，基于已部署 `cc654fb85d2a`，没有混入其他工作区修改。`source-manifest.json` 固定运行代码与前端静态产物；`package-receipt.json` 固定上传包摘要。完整镜像摘要、配置、预算和服务器运行记录只保留服务器。

## 界面行为

- 聊天共享消息列表不再挂载回复底部的研究状态卡；新回答、SSE 收尾、刷新后的历史回答全部适用。
- 正文、原件/证据入口、动作确认和正在执行的简短进度保持。数据日期和缺项仍按原来的回答内容显示；本次不改写、删除或重新生成已有答案。
- 消息的状态、任务明细、原因码、时间与覆盖字段仍通过 `ChatTurnService → save_assistant_message → chat_messages.msg_metadata(JSONB)` 持久化，不依赖前端卡片存在。
- 综合分析生成被关闭时，公共能力接口给出明确不可用状态；页面不再允许提交，服务器也独立拒绝新建任务。明确拒绝是终态，不自动补发旧生成接口。能力查询失败时按未知状态阻止生成。
- 历史任务查询、取消和已有报告访问不被新增创建门禁拦截，认证和原有证据校验保持。

## 验证

最终前端全量 **1,013 项通过**，生产构建通过。后端定向 **97 项通过**（临时真实 PostgreSQL、虚拟认证及固定编排结果，不调用模型/行情供应商），包括 JSON/SSE、同键回放、历史回读、原始 JSONB 状态保留和跨账号拒绝。

扩展检查另发现一项旧英文提示词断言失败，已在修改前的固定基线独立复现；没有计入通过数，也未扩大本轮修复范围。

不新增数据库迁移，不更新预算期限、不清零额度。问财报、全文、付费模型和两个行业 v2 继续关闭。

## 后续检查状态

状态保留在既有 `chat_messages.msg_metadata`；`fulfillment` 表示业务完成程度，`execution_state` 与轮次 `status` 表示执行情况，两者不要混为一谈。检查历史消息时应继续使用已有所有者限制和证据完整性校验。

管理员确需数据库核验时，仅在服务器上对已授权账号、会话和时间范围执行有界只读查询，例如下列参数化 SQL；不要导出正文、凭据或其他用户记录：

```sql
SELECT id, session_id, created_at,
       msg_metadata ->> 'fulfillment' AS fulfillment,
       msg_metadata ->> 'task_completion' AS task_completion,
       msg_metadata ->> 'execution_state' AS execution_state,
       msg_metadata ->> 'reason_code' AS reason_code,
       msg_metadata -> 'task_outcomes' AS task_outcomes,
       msg_metadata ->> 'as_of' AS as_of,
       msg_metadata -> 'coverage' AS coverage
FROM chat_messages
WHERE user_id = :authorized_owner
  AND session_id = :authorized_session
  AND role = 'assistant'
  AND created_at >= :from_time
ORDER BY created_at DESC
LIMIT 100;
```

前端隐藏不会回填旧版本从未存储的字段，也不会把缺失状态补成成功。生产真实登录/对话及完整 G3 验收仍需单独记录。

## 本轮线上结果

最终版本已切流，并完成实际代理的修复版→前版→修复版回切演练。当前由 `32c425c0aed8` 接流；旧容器及镜像保留、停止，预备中间版未接生产流量。公开站点静态产物逐文件校验通过，状态卡样式/模板标记已不在实际产物中。

部署后又在服务器只读核对：原预算政策、额度与截止时间均未改变，模型及财报关闭设置保持。没有新增迁移或主动发起供应商/模型调用。完整私有记录只留服务器。

当前管理员只读检查入口：

```sh
sudo python3 /var/lib/tradingagents-acceptance/release-preparation/analysis-access-32c425c/deploy.py status
```

旧页面需要刷新才能加载新资源。此次交付不计为完整 G3 或真实 Google 登录验收。
