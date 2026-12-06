---
目前完成的工作汇总：

已完成

1. 固定候选与独立测试
- 源码：`/private/tmp/panxiao-tonight-release/source`，干净提交 `7dcce52fc1fa508f2933dff0798f842d8de245a2`；回切提交 `ab980fd727df5fa3e090eaa732d1e21db19df2fe`。
- 候选定向后端 218 项、前端全量 906 项、生产构建通过；回切兼容守卫 4 项通过。没有将主工作区额外测试数计入候选。
- 季报范围依据原生逐页清单判定，不能把年报附注明细不足解释为零或无风险；实际披露业务不能豁免。期间校验更新至 v11，累计和单季分开。七个固定追问保持不变，越界问题用带父快照绑定的结构化答复，不强迫付费生成。
- 全包 SHA256：`0c909c11b46fc5ef8ec58b3c23ec409fc87953d837c25a979b465d54bd8c4f98`，覆盖 643 成员；原 source-manifest 仅逐项列出 520 文件，不冒称逐文件覆盖全部成员。

2. 仅生产服务器保存可恢复备份
- 用户明确只允许现有生产服务器保存。备份为 `/opt/tradingagents/private-backups/full-report-20261113/before-full-analysis-public.dump`；目录 700、文件 600，未下载备份。
- public schema 自定义归档 4,159,033 字节，SHA256 `d5d1532b0edbc978e4dfd6e5cb1f15a471324483bbd65a2d8bd5b6d7a525ed26`。归档目录读取及所有数据解压校验通过；未声称做过完整数据库恢复演练。
- 自动审批先前拒绝了下载生产备份；后续全量配额元数据导出也被拒绝。两项均未执行，分别采用服务器内备份和仅本份 run 的脱敏材料。

3. 构建固定镜像并完成追加式生产迁移
- 发布目录：`/opt/tradingagents/releases/full-report-7dcce52fc1fa`。
- 发布清单 SHA256：`4aaaa8bfebf7d40b6835f8a669c0211964567b9aa1f3dfdf3af4556e6c2597b3`。
- 候选后端：`sha256:efbe8f856bbaaabf7a04d075b2315514b301389fa253400ad147af3c1a81a2fe`；候选前端：`sha256:60a6542f65ab2d167e7de03ffcee278e0ae6395ecb199e44a63a9a638f33f5c6`。
- 回切后端：`sha256:596aa639dea7d4096a8d60a99dbff2146a2fe4e1608f00c01ee3881294b9077c`。它保留旧业务，仅允许已审计的迁移前后两个版本，不放行任意数据库版本。
- 回切版先在私有端口及公网旧数据库通过严格就绪，再将数据库 `y3z4a5b6c7d8` 追加迁移至 `g1b2c3d4e5f6`。迁移后回切版公网、固定候选私有端口均通过严格就绪；原账号、JWT/Google、模型密钥和旧资产保持。
- 02:24 UTC 时公网后端为 `rollback-ab980fd727df`，前端仍为原 `35641ba091bb` 镜像；后续02:43 UTC已完成关闭分析状态的候选前后端部署，见末尾补充。全程没有回退数据库或删除新增数据/旧镜像。

4. 在真实生产身份冻结官方季度报告
- 固定样本 `000333.SZ-2025-q3`，生产真实 report ID `22842`；PDF SHA256 `9367216dcb6d6aaf15d3cfe5b7dc375b665eb3c8946d82d0725fefde48913a90`。
- build ID `edd80478548674d663f8166f5612f6c275617dd793aa276f9395b814f22d64ea`；11 页原生页面、3 个工作包、48 个事实，冻结输入 source gaps/conflicts 为空。这不是专业签核或全文分析完成。
- 实际容器 processor SHA256 `af1b228f34c93ff3d958bc0c7715b41b41a9732a948188ee8830a2de273f5908`，与独立重算一致。

5. 一次真实 Gemini 季报调用失败，已停调
- UTC `2026-11-13T02:22:52.363441+00:00`，首工作包返回 402；请求目标和配置均为 `generativelanguage.googleapis.com`，可安全提取的 billing_reason 为 `unknown`。不能从该收据断言余额不足或根因已核定。
- run ID `5ecb4e0b-d877-4d7d-95eb-8abde147e1ca`，状态 failed / `ANALYSIS_PROVIDER_PAYMENT_REQUIRED`；固定 request key `9e33f3a2-f753-42f6-a976-7dbcedf50d5c`。
- 本轮仅一次登记调用、零缓存；预留 62,814 token，真实用量未知，保守记账不退款。原阶段 8,000,000 上限不变：此前占用 6,314,936，本轮后剩余最多 1,622,250，不把新生产配额表当预算重置。
- 写入本次输出和持久原件目录下的跨任务 402 停标。未重试、未小探测、未继续其他付费追问。私有候选已停止以释放资源，固定镜像、输入、失败记录和服务器备份保留。
- 七问完成 0/7，独立 AI 最终财务复核未执行，publication ID 不存在，Beta 关闭。今晚首份公开可读目标未达到，不能用迁移/构建成功代替上线。
- 只导出本份官方公开 PDF 输入和该 run 必要脱敏元数据：`assets/full-report-tonight-release/first-run-review-packet.json`。最终目标状态：`assets/full-report-tonight-release/final-target-check.json`。

---
下一步：你需要操作

第一步：在现有 Gemini 所属项目中核对本次时间与失败请求对应的服务和计费状态。不要在聊天里发送 API Key。当前收据没有供应商 request ID，也未保存原始错误正文，因此无法只靠该收据确认 402 根因。

第二步：本轮新 402 已触发停调约定，不自动清除停标、改密钥、增加预算或分配新请求重试。供应商恢复后，需要用户针对新的受控尝试明确授权；此前余额确认不重复使用。

第三步：恢复后的同一最终候选仍须完成真实首份结果、七固定追问、独立技术与财务 AI、目标登录/PDF/刷新/隔离/配额/回切及负载证据，再登记 assessment 并单独 publish。没有最终结果前不创建通过评审，也不开放普通用户自助生成。G1-V 专业签核与 AI-only Beta 不混同；其余固定七份及全量 G1 阻塞继续保留。


补充：02:28 UTC 不付费 HTTP 核验
- 共 22 项目标 HTTP 检查通过：公网首页/研究静态入口、Google 配置及严格就绪为 200；公网 auth/me、chat/sessions、自选接口未登录为 401；公网新 Beta API 为 404，符合新页面/API尚未部署的实际状态。
- 固定候选仅在服务器 loopback 端口短暂启动。Beta 列表/详情、内部分析目录/该失败 run、内部审核及旧账号/聊天入口，对未登录与无效令牌均返回 401；没有生成有效身份或读取真实用户会话。
- 完成后候选已再次停止；这 22 项均未派发模型请求。结果在 `assets/full-report-tonight-release/no-paid-http-checks.json`。
- 范围严格区分：已证明回切版在迁移前/后公网均严格就绪，并完成旧业务入口和认证保护检查；未把候选切入公网，所以没有做“候选公网切流→旧版回切”的代理完整往返。未用这些只读检查替代真实正常用户新报告/PDF/七问验收。


补充：单一失败 run 的只读模型配置
- 在固定镜像使用原私有候选配置，短生命周期只读进程查询该失败 run 及其唯一调用；没有发起供应商请求或启动 worker。
- 记录中的 provider/model 与 runtime 配置见 `assets/full-report-tonight-release/failed-run-safe-model-config.json`。包含实际 run 的模型、候选绑定、端点、SDK 重试数、输出上限及 request SHA，不含密钥/其他账号记录。
- 独立财务 AI 指出当前计算目录的 operating_cash_conversion 使用经营现金流/归母净利润，不能无口径地称为同一合并范围的净利现金转化。因本轮尚无生成正文，此项为下一候选标签/分母及适用性修正事项；本轮失败镜像和输入保持原样，不回写历史结果、不冒称已完成修复。


补充：替代供应商只读盘点
- 当前生产容器及两份提供的本地配置均保留 DeepSeek Key；OpenAI Key均不存在。仅确认配置存在，未验证凭据有效、账户额度或模型可用。
- 固定候选的全文结构化适配器、任务入口及Beta验收仍仅实现/允许Gemini；DeepSeek聊天连接可复用，但不能零代码切换，OpenAI事实选择器也不是完整全文适配器。
- 未调用、切换或扩预算；未改失败候选。改造边界及后续重新固定/验收要求见 `assets/full-report-tonight-release/provider-alternatives.md`。


补充：21:43 EST / 02:43 UTC 固定候选已部署，Beta关闭
- 已按PRD§6/§8继续不依赖模型的必要部署，而非停在私有候选。公网 `https://aastock.cloud` 当前前后端均为固定提交 `7dcce52fc1fa508f2933dff0798f842d8de245a2`，后端release为 `full-report-7dcce52fc1fa`；镜像与原冻结发布清单一致。
- 使用现有发布锁和现有Compose配置，实际完成“候选切流→回切旧业务桥接镜像→候选再切流”。三个阶段均通过公网严格就绪、实际容器镜像、旧账号/聊天/自选未登录拒绝、Google配置与首页入口检查。回切不是仅跑钩子或私有端口。
- 156份旧资源均按原SHA保留，新资源67份，无同路径不同字节冲突；三个阶段首页引用的新旧资源均返回正确字节，保留已打开标签页所需资源。
- `FULL_ANALYSIS_BETA_ENABLED=false`。页面已部署在 `/research/full-report-beta`，应明确显示尚未开放；不是打开空报告库并冒称发布。发布API仍受认证保护。
- 部署后只读核对：现有真实管理员服务层读取catalog返回 enabled=false / items=[]；选定失败run仍只有1次调用、0 assessment，持久402停标存在。该服务层检查不是伪造浏览器登录，不能替代独立真实普通用户验收。
- 不启动分析worker、不再派发模型请求，不切DeepSeek，不回写失败候选。首份真实分析和publication仍不存在；P0报告上线未完成。
- 最终清单仍为 `/private/tmp/panxiao-tonight-release/target-manifest.json`，SHA256 `4aaaa8bfebf7d40b6835f8a669c0211964567b9aa1f3dfdf3af4556e6c2597b3`。
- 实际演练证据：`assets/full-report-tonight-release/public-deployment-roundtrip.json`；部署后停调证据：`assets/full-report-tonight-release/post-deploy-no-dispatch-proof.json`。
- 尚待独立真实登录页面复验；已登录旧标签页还需刷新并确认新版路由的未开放状态。没有实际首份正文，不能进行其章节、证据点击或财务质量评分。


补充：公网官方归档与Google配置检查
- 公网 `/api/v1/stocks/CN/000333.SZ/reports/22842/pdf/9367216dcb6d6aaf15d3cfe5b7dc375b665eb3c8946d82d0725fefde48913a90.pdf` 返回200，PDF字节SHA与冻结原件一致；错股票与错哈希都返回404。该路由按既有设计只公开已登记的官方披露原件，不是用户草稿/分析结果。
- 公网Google配置 enabled=true，client_id与保留的运行配置匹配，能发nonce并设置Secure/HttpOnly cookie；nonce内容未保存。这不是完成Google账号授权，真实已登录浏览器复验仍由独立验收完成。
- Google config每次会产生一次性nonce，因此不把三个阶段整体正文SHA不同误判为配置变化；配置一致性由保留运行设置及client_id匹配单独核验。
- 用户已选择继续处理Gemini、暂不换模型。DeepSeek仅为未采用的配置盘点，不属于本次开发或切换；无新增付费调用。
