# 第3/10次开发交付｜R42-01固定包修复

2026-11-29（纽约）。本次是累计第3次开发交付，修复R2来源任务的执行包，**不是启动R3付费阶段**。旧包保持停用，新包仅完成开发自验，待独立复验。R2五只真实收盘来源目标尚未完成。

## 修复及范围

`backend/app/services/provider_request_budget.py`改为从标准库导入`ZoneInfo`并定义`MARKET_ZONE = ZoneInfo("Asia/Shanghai")`，删除预留分支对`chat_industry_ranking`的延迟导入。上海自然日、跨午夜滚动60秒、旧政策与未知请求计数逻辑未改。与旧包逐行差异保存在`budget-dependency-fix.diff`，没有把行业/模型/业务数据库模块搬进包。

包的预算运行范围是固定Beta任务（`run_id=None`、`retry_of=None`），不是整套行业任务运行时。行业run分支依赖不在该包能力内；FiniteTaskLedger及SQL004保持该边界。

新增可重现构建器`scripts/build_ai_beta_executor.py`：显式源文件白名单、禁止覆盖输出、规范化归档顺序/时间/权限，固定全部执行源文件摘要。两次独立构建字节相同；旧tar及旧回执保持原样。

新增`beta-executor-runtime.v1.json`固定第三方运行环境；`verify_beta_executor.py`随包冻结。运行时检查不再止于`--help`。

## 新旧固定对象

| 对象 | SHA-256 |
|---|---|
| 旧包（停用，不上传） | `25b9151175fbf90e1ee4195d5a470d4b5e949a5bea8d378d10f0a09e8c58496d` |
| 旧44文件执行清单 | `3d5550e85d22fb49ac2c0c17464df0c48a4e02c268bfdeacd576eab64fd85519` |
| 新包（待独立复验） | `10dba80fc8b3dd5406ff6ae629261e82ec9ae5351409d2aff3b7e5065b2eac3d` |
| 新46文件执行清单 | `d8e6309f63095bdc99ea33c542c9517dd7b82603de256413b9b894d6960dde8c` |
| Linux基础运行镜像ID | `sha256:00880267e6ea54782023eb48c79ce931c85f428d33a472066034c15081a6bf85` |

新包：`HKNA/update_report/assets/ai-beta-r42-package-fix-20261129/r2-executor-r42.tar.gz`。54个常规文件成员包含46个执行文件、执行manifest及既有身份等材料。未含真实密钥、业务库导出、`.env`、`chat_industry_ranking.py`、路径穿越或链接归档项；验证worker中的凭据是明确标注的合成测试值。新旧摘要和独立重建证明见本轮目录，不能继续使用update_312中的旧包。

## 包级验证方式

```mermaid
flowchart LR
    A[校验固定tar摘要] --> B[Linux固定镜像 Python -I]
    B --> C[只解包本包 不挂载仓库]
    C --> D[限制app导入路径及逐文件摘要]
    D --> E[同一临时权威库 原额度预留事务]
    E --> F[七次Mock HTTP 五份capture]
    F --> G[独立验收库 快照和答案]
    G --> H[JSON 证据 SSE 原键回放]
```

- 测试控制器使用完整仓库的夹具准备**合成**权威/验收数据库及合成原件；Linux执行器不挂载仓库、测试源码、用户配置或真实凭据。容器只挂载固定tar和合成工作目录。
- 使用本机已有镜像，`--pull never --platform linux/amd64`。这是macOS Docker上的Linux/amd64容器验证，**不是生产服务器验证**。Python 3.12.16；asyncpg 0.31.0、httpx 0.28.1、SQLAlchemy 2.0.49、FastAPI 0.136.1、Pydantic 2.13.4。完整依赖版本清单单独留存，镜像ID固定其第三方依赖与时区文件。
- `-I`、仅包内backend路径、应用模块导入限制和逐文件hash检查共同防止宿主代码回退。基础镜像中的旧业务代码不能充当未冻结依赖；每个已加载app模块的实际来源列在`linux-full.json`，全部在包内。
- 执行器使用只读根文件系统、去掉能力和新增权限、内部Docker网络；Python连接检查仅允许测试PostgreSQL的IP/端口。PostgreSQL另在本机回环端口供宿主夹具使用，不对公网开放。
- operator的`check → capture → replay`实际运行；仅在隔离验证进程中替换HTTP transport为MockTransport，未新增生产测试开关或测试permit。真实预留、SQL触发器、归档、准入、事务提交和回读代码不替换。

### 原R42探针的保留方式

旧完整探针逐字节保留。其外层包含“子进程失败后，用完整仓库作对照采集”，成功预留后该对照应被一次发送保护拒绝，不能把它当作新的成功合同。因此：**原样重放原预留子进程代码**，结果`reserved=true`、退出0；另以新包独立验证完整流程，不修改旧外层或历史失败结果来伪造通过。原子进程代码摘要：`bffa6801f39ab128b9b1ddd6dbaa8a34f292a0d82b7d2bcf11c52b46854baaa7`。

### 八项新增包级回归

1. Linux实际第一slot预留、同ID再次预留返回false，0次模拟发送。
2. Linux完整operator、七次模拟HTTP、五只capture/快照/答案，JSON、证据、SSE和跨owner拒绝；重复采集/原键重放不新增发送。移走合成原件后503，恢复后可读。
3. Linux取消后仍保留请求/未知状态，拒绝重发及下一slot。
4. Linux超时后保持计数和停止状态，拒绝重发。
5. Linux预留COMMIT后回调抛错，无法确认时0次发送；连接释放、重启不重发。
6. Linux过期任务窗口拒绝发送，不新增预留。
7. Linux进程在模拟HTTP进入后被SIGKILL（退出137）；新容器读取原账本和持久intent后拒绝重发，累计仅1次模拟发送。
8. 原R42预留子进程逐字节重放对新tar通过，不能从仓库回退。

完整包场景同时核验上海午夜日计数正确切换、滚动分钟跨午夜不清零、unknown历史永久计数，未借修包改变预算语义。

## 最终结果及未完成项

后端300项（原292+新增8）、工具/合同43项、原16探针、R40四反例及R41六来源探针均通过，无失败/跳过。原120重新执行仍22/91/7，Beta50仍26隔离通过/24阻塞，真实来源+模型交付0。前端未改，未重跑前端或构建。细节以本轮JUnit、`summary.json`及逐场景JSON为准。

未访问服务器、未上传新旧包、未修改浏览器权限、未激活预算、未取真实Tushare数据、未调用Gemini/countTokens、未操作生产或财报/全文开关。原付费账本未启动、复制或重置。

**待独立复验R42-01；正式服务器运行与来源合同仍未验收。** 公共身份、已有用户授权确认不重问；后续仍须整理私有profile、归档、已有授权材料、固定镜像/代码组合及最终七次有限清单。新包Linux验证不替代供应商真实数据准入，也不构成上传/付费/生产放行。

## 可复验命令

在同一工作区执行（不拉取镜像；自动清理本轮临时容器/网络）：

```bash
R42_FOCUSED=1 backend/.venv/bin/python HKNA/update_report/assets/ai-beta-r42-package-fix-20261129/run_checks.py
```

上述开发脚本重跑会更新本轮开发测试日志；独立验收应复制控制器和原探针到新审阅目录保存，勿覆盖开发记录或历史审阅目录。包及旧回执本身不得覆盖。完整回归去掉`R42_FOCUSED`；原120使用`run_ai_engine_v2_acceptance.py --output`指定新的目录，不变更用例。

同源码重建时，指定**全新**输出路径：

```bash
backend/.venv/bin/python scripts/build_ai_beta_executor.py --output /private/tmp/r42-executor-review-new.tar.gz
```

预期tar摘要为上表新包摘要。独立复验通过后，才安排合格新包的服务器传输与目标环境审核；此时再处理既有上传受限问题，当前无需用户上传旧包或再次调整扩展权限。
