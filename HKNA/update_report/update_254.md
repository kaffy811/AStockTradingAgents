目前完成的工作汇总：

已完成

1. 修复公司页与聊天的新闻范围不一致。
- 本机代码确认：公司页使用媒体关键词新闻，原聊天只读已入库官方公告，默认时间范围也不一致。未读取生产日志，不能断言生产实际运行版本。
- 新增 `backend/app/services/company_news_digest.py`，聊天主入口与新闻工具共用，复用公司页媒体服务，同时保留官方公告的严格核验。
- 默认近72小时；支持近N小时/天/周/月（最多720小时）、今天、昨天、本周、本月。日历采用北京时间；不支持或冲突范围先澄清。
- 媒体须通过来源链接、公司/代码明确提及和时间范围检查；分别标注公司标题报道、行业/榜单正文提及与官方公告，媒体不当作已验证公司事实。

2. 增加可用部分优先回答及异常降级。
- 新闻来源并发、分别限时8秒，一路异常仍展示另一路结果；缓存结果明确标注，过期空缓存不能等同于正常无新闻。
- 新闻回答包含真实查询范围、截止时间、原文链接与本次证据快照；区分缺公司、缺时间、来源异常、正常空结果和部分结果。
- 新增 `research_guidance.py`，通用问答在没有可用证据时提供估值、财报、行情、消息、比较及风险的分析方法；复合问题可以覆盖多个维度。明确尚未进行公司实证分析，不生成公司数字、事件或结论，不为该兜底额外调用模型。
- 保留专用指标、官方披露、财报和行业来源边界。未宣称已经实现所有行业新闻、所有复合问题或新闻因果分析。

3. 改进前端显示。
- 新闻结果使用“已整理现有消息”等具体状态，媒体原文可点击；明确媒体关键词检索与覆盖限制。
- 新闻查询截止时间按北京时间展示；需要澄清时不再展示无意义的“未提供”数据行。
- 公司页失去表格结构的密集数字摘要改为提示查看原文，保留标题、来源和安全链接；时间文案遵循页面实际窗口。
- 修正隐藏供应商链接后残留的损坏Markdown；普通行情页面维持原有来源展示规则。

4. 本机验证完成。
- 后端相关回归：**266 passed，34 skipped，2 warnings**。覆盖新增新闻/方法兜底、证券路由、概念解释、官方披露、来源边界、流事件和会话合同。
- 34项跳过均为依赖私有PostgreSQL连接的集成用例，本轮没有配置该测试数据库；不能据此宣称真实数据库、JSON/SSE持久化历史回放已验收。
- 前端全量：**95个测试文件、951项测试通过**；生产构建通过。
- 新增离线测试覆盖：截图式行业榜单、主聊天入口、代码/公司名称、唯一公司连续追问、部分源故障、缓存、错误公司/交易所、恶意链接、日期窗口、新闻状态卡、摘要清洗及无资料分析方法。
- 已有警告：Pydantic重复校验器、crypt弃用、Vite CJS接口弃用和较大构建分块；本轮未改变相关依赖。

5. 留存范围、验证与发布边界。
- 场景矩阵及实现说明：`docs/chat-answerability-and-news-parity.md`。
- 本轮相关20份文件快照与SHA256：`HKNA/update_report/assets/chat-news-answerability-fix/verification-receipt.json`及其`snapshot/`。
- 快照含所选文件原先已有的修改，**不是可直接部署的固定候选，也不是对生产基线可直接套用的补丁**。当前工作区和构建产物混有其他开发工作，不应直接整包上线。
- 本轮没有操作服务器、调用付费模型或调整额度；未修改数据库迁移和财报开关，未改变财报三阶段真实验收状态。
- 供应商仅提供有限最近记录；最多检索近30天不表示拥有完整历史覆盖。8秒为调用方等待上限，底层同步请求仍可能继续执行，需要在部署环境单独验证并发、连接超时与线程池表现。

---
下一步：你需要操作

第一步：开发在隔离候选中整合update253及本轮修改，校验新增服务确实进入镜像；保持财报生成开关现有状态。先复核场景矩阵与快照收据，不要直接部署当前混合工作区。

第二步：复现本机回归（项目根目录；示例使用不可访问的本地测试连接及空模型密钥）：

```bash
DATABASE_URL=postgresql+asyncpg://offline@127.0.0.1:1/offline SECRET_KEY=offline-no-network-check GEMINI_API_KEY= DEEPSEEK_API_KEY= OPENAI_API_KEY= backend/.venv/bin/python -m pytest -q backend/tests/test_research_guidance.py backend/tests/test_company_news_digest.py backend/tests/test_chat_company_news_ranking.py backend/tests/test_market_io_resilience.py backend/tests/test_chat_concept_routing_regressions.py backend/tests/test_chat_principles.py backend/tests/test_phase7c1_cninfo_official_event_research.py backend/tests/test_phase7d_p0_7_theme_fail_closed.py backend/tests/test_phase7e_p1_6_explicit_symbol_routing.py backend/tests/test_c13_streaming_events.py backend/tests/test_chat_round2_turns.py
cd frontend
npm test
npm run build
```

第三步：发布前使用隔离私有PostgreSQL测试实例配置`TRADING_CHAT_TEST_PG_URL`，补测会话持久化、JSON/SSE、历史回放、证据权限；在预发布环境核验真实媒体供应商与公司页一致性及并发降级。固定候选、校验和与回滚版本后再进入服务器发布。财报功能仍按原三阶段真实验收要求独立判断，不能用本轮聊天测试代替。
