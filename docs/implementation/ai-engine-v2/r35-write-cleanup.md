# suggest35：登记、领取及写事务清理

日期：2026-11-24。范围仅为未挂入生产的 V2 零模型 PostgreSQL 报价链路。R34-01 已获独立复验关闭；本轮针对 R35-01/P2，不重开原一致读取问题。

## 根因与修复

登记和领取仍使用 `async_sessionmaker.begin()` 的组合上下文。本机安装一次 `after_commit` 异常回调后，两个入口的数据均已提交，但事务退出抛错会跳过后续会话关闭，各留下1条占用连接。原始5项探针在修复前为 **3通过、2失败**，失败后由测试显式关闭会话，不留下实际连接。

新增 `backend/app/ai_engine_v2/transactions.py::write_transaction()`：

```python
@asynccontextmanager
async def write_transaction(
    sessions: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    async with asyncio.timeout(3), sessions() as db, db.begin():
        yield db
```

该片段省略导入，完整可运行实现位于上述模块。独立的 session 与 transaction 上下文按逆序退出：事务退出抛错时，外层 session 仍负责关闭。正常返回、异常及取消都走相同清理边界；不吞异常、不自行重试。

四个入口统一接入：

| 入口 | 保护内容 |
|---|---|
| `PostgresAdmissionStore.accept` | 已提交的 run、幂等键、上下文revision及dispatch保留；提交前失败则原子回滚 |
| `PostgresTemplateRuntime._claim` | 已提交的running、claim_token及status事件保留；不重置fence，不重新派发 |
| `PostgresTemplateRuntime.process` 最终提交 | 保留已修好的答案、证据、事件及终态同事务，仍有提交后异常清理断言 |
| 同方法失败记录分支 | 同样关闭session；本轮补测提交后异常，failed及失败事件持久化，答案仍为空 |

四个写事务统一限制为3秒；失败记录原来无此局部超时，本轮也纳入短事务边界。该限制不控制整个worker或供应商请求。provider I/O、SSE输出及等待不得放进该helper。

不改SQL语义、DDL、公开Schema、API或SSE事件结构，不修改只读REPEATABLE READ实现或默认连接池隔离级别。没有新增重派、解除fence或扩大付费请求的逻辑。资源归还不能推断事务未提交；发生提交后异常时，调用方仍须按原key/run回读确认。

## 正式回归

新增 `backend/tests/test_ai_engine_v2_write_cleanup.py`，共9项真实隔离PG测试：

- 两个原资源反例：提交后异常仍抛出，但连接占用归零；增加已提交状态和同键恢复断言。
- 两个正常路径：登记、领取及重复读取后连接归零；只存在一份登记/dispatch。
- 四个提交前中断：登记/领取分别覆盖普通异常及取消。真实INSERT执行后中断，确认未提交的状态、事件和领取凭证回滚；显式确认回滚后可正常再次执行。
- 一项失败记录提交后异常：保留failed和唯一失败事件，答案为零，fence保持；同键仍回原run，不能再次执行。

最终 **90项后端通过、0跳过、无警告**：原81项+新增9项，其中30项使用真实本机PG。原双进程worker、提交失败回滚、同键恢复、跨账号/跨run/hash、一致读取及SSE回归继续通过。连接回收与未处理异常警告均升为错误。

原始独立5项探针未经改动复跑，修复后 **5通过**。这5项与正式回归语义重叠，不另加到90项里。参考合同另34项通过，后端与参考合计124项。前端本轮无改动且不重跑，之前1045项和构建仅为历史基线。

CI已添加新文件，并将两类连接/未处理异常警告升为错误。11份JSON Schema及OpenAPI共12份对照一致，未覆盖导出。120条真实应用仍为0，缺材料门禁继续失败。

## 本机复跑与工件

已有本机隔离PG运行包时，在仓库根目录执行：

```bash
bash HKNA/update_report/assets/ai-engine-v2-r35-remediation-20261124/run-local-postgres.sh
```

脚本只使用新建私有临时PG/Redis、合成账号/快照及Unix socket，TCP监听关闭；结束停止临时服务。不接受生产URL，模型/供应商变量清空。CI使用其独立测试服务，隔离库未配置时的skip不能计入通过。

工件位于 `HKNA/update_report/assets/ai-engine-v2-r35-remediation-20261124/`：修复前后原探针日志、90项最终日志、34项参考日志、合同比较、缺回执门禁、源摘要及verification.json。源摘要标识本机代码，未冻结成正式发布镜像或提交。

## 尚未完成

本轮只验证本机提交后回调异常、提交前异常和取消，不代表真实网络ACK丢失、数据库中断或付费结算已验。V2仍不接生产，未访问生产、部署、调用模型/供应商、改动预算或开关。

独立复验该P2后继续正式来源/权限适配、worker死亡确认和安全接管，再冻结同一候选执行120条真实应用及登录/浏览器/负载/回切/交易日观察。当前仍只有死亡止损，不宣称自动恢复完成。
