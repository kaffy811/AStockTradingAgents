目前完成的工作汇总：

已完成

1. **读取并核对三份输入资产**
- 已读取 `PRDV2.pages` 正文；Pages 表格以原件指定的仓库完整版补齐，不宣称进行了完整页面/表格版面解析。
- ZIP 中 22 个同路径参考文件与 `docs/ai-engine-v2/` 逐字节一致；已读取详细技术规范，输入摘要保存于 `docs/implementation/ai-engine-v2/input-manifest.json`。
- 附件中的命令与角色提示视为设计输入，不作为生产迁移、模型调用或上线授权。

2. **P0→P1 技术方案与冻结契约**
- 主交付：`docs/implementation/ai-engine-v2/README.md`，含实施顺序、Mermaid、接口与错误码、来源/PIT/能力/预算边界、页面接入和验收条件。
- `backend/app/ai_engine_v2/contracts.py`：六个独立状态、StandardDataPacket、覆盖分子分母、PIT时间校验及请求白名单。
- `sql/001_foundation.sql`：独立草案schema、不可变快照/答案、owner+key唯一约束、上下文revision、公开事件与私有派发outbox、预算关联字段及状态JSON一致性约束。未登记生产Alembic head，未对生产应用。
- 导出JSON Schema、Chat工厂OpenAPI、完整/部分/历史/缺失/失败五类合成包。

3. **可运行后端核心骨架**
- `router.py`：主数据Trie、最长匹配、歧义候选、后缀冲突、范围切换清空旧证券、可选本地分类器端口及能力/主体复核。完整主数据、L2模型和复杂多任务分解尚未接入；未宣称真实全A词典p99已达标。
- `factors.py`：以日历left join保留缺失/停牌日期，有限正OHLC、单位、窗口、复权版和可得时间检查，亏损PE为NULL，大单独立口径。
- `evidence.py`：服务端正式快照重载端口、同过滤条件正反召回、伪造检索记录丢弃、结构化张力规则；正式来源仓库/归档适配尚未实现。
- `renderer.py/claim_guard.py/claims.py`：从参考包提升为包内运行契约；严格语义模板、引用、单位、期间、PIT、裸数值与能力检查，失败只重建已验证模板。
- `model_service.py`：402/超时单次后降级、已核验证据保留；准确tokenizer、PG预算预留/结算和真实Gemini适配为未接通端口，不借现有个股Key或恢复财报。
- `streaming.py/api.py`：完整候选缓冲→校验→由runtime提交→已提交事件；半截占位符/UTF-8不透传。done必须对应已提交答案；恢复GET不注册新任务。
- `turn_store.py`：真实PG所有者、唯一登记、request hash与CAS、一次派发底座。完整worker、预算、答案/证据提交和旧Chat适配仍待接入，不将局部登记测试当成全链路幂等收费验收。
- `modules.py/screener.py`：局部降级、白名单DSL预览/确认执行、排除原因、Decimal用户风险测算。正式行情/规则/费用/账户适配待验。

4. **Vue 3 + TypeScript 组件骨架**
- `frontend/src/components/v2/`：导航、可收起AI入口与预留侧轨、独立状态徽章、局部模块容器、市场工作台、双模选股器、量化体检、参考位置尺、个股模块容器和用户风险参数表单。
- 缺资金不绘图；少于三个完整维度不调雷达插槽；缺维度不补0；解析不自动执行，手动恢复筛选保留原key。
- API客户端只传页面引用，POST保留TurnTicket，重连只GET。
- **未替换当前 App.vue、AppHeader、BottomTabBar、ChatCopilot 或旧技术指标调用者。现网遮挡、旧路由和因子风险不能据此宣布关闭。** 新组件通过编译/行为测试，不等同于目标浏览器像素验收或全仓TypeScript静态检查。

5. **测试、CI与发布门禁**
- 当前底座/隔离PG：35通过、0跳过，其中4项真实本地PG用例，使用合成用户/会话和独立会话并发，未做两个真实worker进程测试。
- 原参考契约：34通过。
- 前端全量：1,037通过，107文件，其中11项新增组件/传输测试。生产构建通过，既有大chunk提示保留。
- `scripts/check_ai_engine_v2_release.py`：固定120条应用回执、候选/夹具摘要、P0全零及trace路径/哈希校验；缺少回执实际返回失败。
- `.github/workflows/ai-engine-v2-contracts.yml`：无生产Key、无付费、无部署的测试工作流；未远程执行GitHub Actions。正式发布前仍需冻结action/image摘要、完整依赖哈希锁和实际120条应用trace。
- 本轮120条是已有用例定义，实际应用执行为0，不写“120条验收通过”。本轮没有模型、Judge、行情供应商调用或生产访问。

6. **保留边界与证据**
- 现网个股分析、基础Chat、问财报/全文及行业v2开关保持原样；预算没有扩大或续期，未部署。
- 证据和范围摘要：`HKNA/update_report/assets/ai-engine-v2-foundation-2026-11-24/`。未冻结新的发布候选，主工作区其他修改未覆盖。

---
下一步：你需要操作

第一步：开发从 `docs/implementation/ai-engine-v2/README.md` 的 P0-01→P0-07 顺序执行；先补真实主数据、正式快照/归档、交易日历与模块状态适配，逐项替换现有调用者，不能直接把骨架视为上线成品。
第二步：整合现有Chat轮次的一个工作单元，完成完整状态CAS、worker、独立预算和答案/证据/outbox事务；用同候选、双worker、故障注入和真实登录验证。财报/全文与未批准付费能力继续独立关闭。
第三步：通过P0后再挂接选股/量化/风险页面及正式规则；收齐120条真实应用trace、负载、回切与两个交易日材料，再运行发布门禁和独立签核。
