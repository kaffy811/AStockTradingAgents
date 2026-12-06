目前完成的工作汇总：

已完成

1. 默认零模型的部署门禁
- `scripts/release_gate.py` 默认 `--mode deploy`。HTTP 层在发送前阻止聊天生成、问财报强制刷新、翻译、模型诊断和任务创建等请求；仅允许列明的只读接口及 Google 登录 POST。不会因“预期 403”而发送诊断请求。
- 新 `replay_fixture` 必须指向验收账号已有已完成轮次及两个证据哈希；部署只回读，不创建替代聊天。缺少材料在运维钩子和迁移前停止。
- `report_archive_sha256` 配合已有 `report_fixture`，按证券、报告 ID 和 PDF 哈希 GET 原件，核对类型、PDF 标识、大小边界及完整摘要。失败不回退到下载、解析、索引或提问。
- 私有候选、旧服务、切流后的公共入口及故障回切均保留相应回读。生产首页和自选探针不再因 Alembic head 已超过历史固定值而被跳过；原时点、来源和缺失数据校验保留。

2. 部署、模型冒烟与报告发布的执行边界拆开
- 显式 `--mode model-acceptance --allow-model-calls` 只验证已经部署的同一候选，仍要求固定镜像、严格就绪、真实认证、新轮次/证据、诊断拒绝、财报原件事实及真实 Gemini 调用审计；不再迁移、启动容器、切流或写部署日记。
- 该模式的输出明确为模型冒烟，不代表全文报告生成、固定七问、独立 AI 或报告发布通过。执行开关不授予预算，也不恢复用户的暂停决定；本轮未执行此入口。
- 部署日记记录检查模式，零模型通过记录不能复用为模型通过。`--resume` 仅用于部署；老的含模型发布恢复需要原核准控制器与对应授权，不删日记绕过。
- 三个运维钩子得到检查模式和是否允许模型的明确环境值。钩子仍属受信任代码，需要固定审计；本机测试不证明服务器其他进程绝无调用。
- 数据库版本相同则只做结构核对，不启动迁移容器。容器启动显式限定 API 和前端，不隐式启动数据任务或财报 worker。

3. 离线验证与真实历史成本复算
- **170 项本机离线测试通过**：发布门禁及新零模型场景 99 项，财务语义正反例与官方本地 PDF 71 项；无真实数据库/Google/模型调用。HTTP、Docker 和钩子使用明确的替代件，不冒充目标环境验收。保留一项既有 Pydantic 重复校验器警告。
- 覆盖发送前拒绝、错误账号/失败轮次/改变证据、归档被替换/HTML/截断、模式越权、跨模式续跑、正常切流与故障回切、同版本跳过迁移及独立模型验收不操作部署。
- 对旧 run `569a22c4-76a3-4a8c-badf-3387c04e27df` 重新分组：34 次、549,072 tokens；章节、修复及支持复验合计 443,315，占 **80.74%**。没有输入/输出/推理分项的现有投影，不补造分项。
- 旧记录中去掉修复组后的 24 次/405,481 tokens 仅是历史拆账，不是已实现的未来节约。没有新模型实测，“15 次以内”仍为试验目标，尚未实现或证明。批量跨章支持度与阶段输出上限保留后续开发，不为省调用削减质量检查。
- 测试及控制器 SHA 见 `assets/full-report-offline-delivery/implementation-receipt.json`，成本明细见 `historical-cost-regrouping.json`。

4. 文档与暂停决定保留
- 更新 `docs/deployment_docker.md` 的默认模式、现有轮次/原件字段、按需迁移、独立模型模式及钩子契约；同步快速交付方案中的本轮落地进度。
- **本轮只有本机修改，未连接或操作服务器，未构建/部署新镜像、调额度、调用模型或发布报告。** `217f638…` 是最近已核验的服务器基线，本轮未重新查询线上状态。
- 用户“维持 1,000 万，暂不调用”继续生效，未重新询问增额。现有 `USER_DECLINED_INCREMENT_MODEL_CALLS_PAUSED` 状态、旧 partial/FAILED 和预算记录均未重写。

---
下一步：你需要操作

第一步：当前无需操作服务器、填写密钥或重新确认预算。可以仅在本机复跑本轮测试：

```sh
cd /Users/kaffy/Documents/TradingAgents
FULL_REPORT_GOLDEN_DIR=/private/tmp/panxiao-g1-originals/golden \
DATABASE_URL=postgresql+asyncpg://offline@127.0.0.1:1/offline \
SECRET_KEY=offline-no-network-check GEMINI_API_KEY= DEEPSEEK_API_KEY= OPENAI_API_KEY= \
TUSHARE_TOKEN= REDIS_URL=redis://127.0.0.1:1 \
backend/.venv/bin/python -m pytest -q \
  backend/tests/test_release_gate.py \
  backend/tests/test_release_gate_zero_model.py \
  backend/tests/test_full_report_causal_assurance.py
```

第二步：后续获准部署时，从验收账号现有轮次填 `replay_fixture`，从已登记原件填 `report_archive_sha256`；随固定清单采用 `--mode deploy`。本轮并未执行此命令。独立模型入口仍禁止运行，直到用户主动改变暂停决定；参数开关不能代替授权。

第三步：继续离线优化时，先利用当前已实现的误拒修复和检查点，再做证据充分性预检、批量支持度与按阶段输出上限。集中必要修改后冻结一次候选；只有用户主动恢复调用后才验证真实质量、成本、七问及正式阅读。当前不能宣称 AI 全文分析已上线。
