# R1/10｜五证券来源合同与同轮复验交付

状态：技术自测交付，**pending_independent_review**。2026-11-29，America/New_York。生产/V2/财报/全文/付费入口保持原状态。本文件不批准续期或实际请求。

工件根：`HKNA/update_report/assets/ai-beta-r1-20261129/`。R1的唯一技术交付在本文件和update_309归集；中间自测日志保留在子目录，不单独计为对用户交付。

## 六项交付

| 任务 | 产物 | 当前结论 |
|---|---|---|
| R1-01 样本/能力 | scope.v1.json、identity-evidence/、server-identity-receipt.json、capabilities.v1.json | 五只身份已核对；行情准入均pending_real_source；无替换 |
| R1-02 合同/规划 | beta_scope.py、beta_equity_source.py、prepare_ai_beta_source.py、profile-draft.v1.json及三阶段计划 | 可运行；真实源未调用；行业准入未放宽 |
| R1-03 验收映射 | acceptance-mapping-50.v1.json、application-frozen/ | 50项全映射；26项现有程序夹具交付通过、24项阻塞；真实来源+模型交付0 |
| R1-04 同轮复验包 | 原探针、run_checks.py、四组日志/XML、existing-paid-evidence-readonly-check.json、frozen-source-manifest.json | 技术自测通过；原R40及模型适配独立关闭均待产品经理复验 |
| R1-05 来源/预算包 | source-budget-proposal.v1.json | 首日2+5=7次；第二日日期待定、上限6次；政策与模型计划均未批准/激活 |
| R1-06 R2操作单 | r2-source-operation-order.md、evidence-index.json | 精确列出执行接线、审批对象、字段/路径、原件和停止条件；不再全量盘点 |

## 身份与数据分开

| 完整身份 | 名称 | 独立依据 |
|---|---|---|
| CN/SZSE/000001；000001.SZ | 平安银行 | [深交所披露2025年年报第9页](https://disc.static.szse.cn/disc/disk03/finalpage/2026-03-21/dfd80de4-dbef-407a-981a-6b62cfef0d8b.PDF#page=9) |
| CN/SSE/600519；600519.SH | 贵州茅台 | [正式半年报第4页股票简况](https://static.cninfo.com.cn/finalpage/2026-08-15/1225475868.PDF#page=4) |
| CN/SZSE/000333；000333.SZ | 美的集团 | [正式半年报摘要第2页](https://static.cninfo.com.cn/finalpage/2026-08-29/1225531403.PDF#page=2)；只取A股身份 |
| CN/SZSE/300750；300750.SZ | 宁德时代 | [公司披露半年报摘要第2页](https://www.catl.com/uploads/1/file/public/202507/20250730224225_i0xf0ohx8r.pdf#page=2)；与H股明确区分 |
| CN/SZSE/002428；002428.SZ | 云南锗业 | [正式半年报摘要第1页](https://static.cninfo.com.cn/finalpage/2026-08-28/1225520954.PDF#page=1) |

本轮通过浏览工具读取公开原件的身份段，并保存URL、页码、观察时间、最小摘录及摘录文件摘要。**identity_extract_sha256是摘录文件摘要，不冒充PDF字节摘要，也不是财务事实原件**。财报只用于身份核对，没有分析财报或恢复问财报。

另在服务器读取前轮固定主数据文件，核对五条均唯一、名称/交易所匹配、asset_type=stock、导出状态active。完整5,598条候选仍留服务器且approved=false；没有据此承诺当前可交易、无停牌或历史point-in-time版本。最小对照回执见工件，私有原件路径为`/var/lib/tradingagents-acceptance/ai-v2-source-inventory/beta-r1-identity-comparison-20261129.json`。

首发能力版本为`panxiao_ai_beta_scope.r1.v1`。服务端模块生成同一能力文档，区分目标能力与实际availability；默认三条投教推荐，收盘解读推荐必须另有已准入快照及模型授权。该合同不是生产开关；前端和执行域的实际接线安排R5/R4，不宣称本轮已改现网。

## 实际业务代码

- `backend/app/ai_engine_v2/beta_scope.py`：严格五只、沪深覆盖、完整代码/交易所一致性、独立身份引用、名单摘要、能力/关闭清单。身份与quote_admission分开；未核对对象、未来身份、越界身份拒绝。
- `backend/app/ai_engine_v2/beta_equity_source.py`：独立BetaSourceProfile、RequestSlot、纯规划器及BetaEquityAdmission。不继承PublishedSourceAdapter/ArchivedInputAdmission，不改原行业逻辑，不用测试permit。
- `scripts/prepare_ai_beta_source.py`：真正可执行的check-only入口。没有execute/approve选项，不读Token、不发HTTP，输出采用独占文件及0600权限。
- `scripts/map_ai_beta_r1_acceptance.py`：从实际应用trace与原探针生成50项映射，核对trace摘要，不能生成全绿观测。

来源准入要求：服务器固定的profile摘要、真实PrivateSourceArchive、签名来源用途审核、原始用途材料、身份摘录、元数据/日历/日线回执及真实raw字节。每个回执绑定账号、release/image、接口、字段、参数、清单摘要、请求ID、完成时点和原始哈希。外部传入approved或金融JSON不能取代这些材料。

真实日期须由calendar确认，未来/无时区时点拒绝；读取的历史交易日只表示“截至本次真实采集时点可得”，不得回填过去已知。原行业同日限制保留。供应商源时间未提供，输出source_time=None；available_at取全部必要材料可得时点最大值，不用采集时间伪造披露时间。

输出目前只有名义未复权close（CNY）；其余OHLC及成交字段用于原行质量核对，单位表在代码UNITS中。Tushare daily的vol为手、amount为千元，pre_close为除权昨收口径；本轮不推出跨期收益、复权技术指标或胜率。[官方日线字段](https://tushare.pro/document/2?doc_id=27)

**连接点仍须在R2落实：**现有行业HTTP客户端拒绝daily(ts_code,trade_date)，SourceQuotePackets还要求PublishedSourceAdapter。不能把新对象伪装成旧类。本轮交付已验收的BetaAdmittedClose读原件端口，R2按操作单实现专用有限捕获和原生Beta快照桥接；未接通前不会有可发布的Beta金融事实或Fact ID。

## 验证与计数

最终自测：255项后端（含23项新来源/能力测试）、43项工具/参考合同、原16探针及R40原4反例通过；均为隔离程序测试。四份XML留存逐项node ID和耗时，不把合成传输当真实API。

R40复验包含四原句、正常单意图、待处理范围、JSON/SSE/证据、旧片段路由及重哈希篡改。四原反例文件与前轮逐字节一致；具体自测由本轮开发执行，不能自签独立关闭。

Gemini适配复验使用真实临时PG和MockTransport，覆盖原子预留、唯一派发、402/超时未知停调、解析失败保留usage、owner与回放；没有真实countTokens或生成。原付费库没有启动、重建或重置。

两笔旧真实回执只读核验：模型版本及原始响应摘要一致、总2,421 tokens、同键回读一致；持久dump的trial_calls=2、三个预算桶均为2次/40,000预留tokens/400分。备份字节摘要与原停止回执一致。535个旧受检文件保持原摘要；**旧真实调用没有验证R1新增模块**，不能并入R1真实来源/模型数量。

首发50项：26项passed_fixture_application、24项blocked；这不是发布验收通过数。12条必须真实来源+真实Gemini的项目均未执行，不能用模板/替代件补齐。SSE仅完成流后的游标回读不足以认定中途断流恢复，仍阻塞；I10旧403与实际404差异保留，等待明确Beta合同裁决。

原120条最终仍为22通过、91失败、7阻塞，144个P0单元格未知；目录、预期、历史工件未修改。R1新清单不覆盖旧完整V2门禁。

本轮供应商账户API请求0、Gemini生成0、真实countTokens0、新预算预留/费用0；未续政策、充值、部署或改生产开关。公开身份资料查阅另列，不能混成行情采集回执。

## 同轮独立复验与R2

受检入口、源码/配置摘要和原探针在frozen-source-manifest.json、delivery-manifest.json及evidence-index.json中。R1状态delivered_pending_review；只有产品经理实际复验后可改passed。交付占用第1轮，不重置十轮计数；R8灰度、R10公开目标不变。

R2唯一主目标：**在经审核有限政策和同账号账本约束内，取得五只证券至少一个真实收盘日原件，完成单证券Beta正式准入。** 不扩行业、筛选、财报或付费模型。操作与精确缺项见[r2-source-operation-order.md](r2-source-operation-order.md)。
