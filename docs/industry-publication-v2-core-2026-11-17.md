# 行业数据链路 v2：本地发布核心交付

日期：2026-11-17。第二批追加：来源准入已有[本地实现](industry-source-admission-local-2026-11-17.md)，新封存/发布需显式注入该校验器；真实供应商和共享预算仍待验收。以下原核心范围仍保留。

依据：`industry-data-chain-development-spec-2026-11-17.md`。

本轮只实现并验证录制输入的质量门禁、版本化封存、发布/撤销/回退及聊天读取核心。未部署、未连接生产、未调用供应商或模型、未建立长期调度；不能据此宣称线上行业功能已恢复或 IND-01—08 全部完成。财报问答、全文生成和付费模型开关未改动。

## 1. 已实现的边界

```mermaid
flowchart TD
    A[可信任务提供的录制输入\n真实来源准入仍待接入] --> B[身份/日期/数值/成员/原始覆盖率校验]
    B -->|无合格一级行业| X[quality_rejected\n保留质量报告，不创建发布]
    B -->|至少一个合格行业| C[不可变输入版本 + revision候选]
    C --> D[显式promote：CAS发布指针 + 不可变事件]
    D --> E[只读小型发布快照]
    E --> F[聊天正文与v5证据同轮次保存]
    F --> G[历史回读及账号归属校验]
    D --> H[显式撤销/回退：追加事件]
    H --> E
```

三个优先问题在 **v2 本地核心** 的处理如下。原 v1 采集器没有被改写，也没有改动其已发布数据。

| 问题 | 本轮实现 | 验证边界 |
|---|---|---|
| 成分全失败仍发布 | 无合格 L1 则 quality_rejected；候选、head、事件均为零 | 合成输入 + 真实隔离 PostgreSQL |
| 同日失败不能安全修复 | 新 request、新 run、新 revision；旧输入、发布及事件禁止 UPDATE/DELETE | 同日 revision2、历史时点读取、CAS、取消竞争、提交失败回滚 |
| 统计与热股筛选混用 | 行业单独使用全体有效成员；覆盖分母与统计样本一致，不调用热股 ST 过滤 | ST 正例、缺行、L1 交叉、L2 排除、89.96% 拒绝 |

固定九个 SW2021 L1；半导体 L2 不进入同榜。统计使用 Decimal；90% 门禁用整数交叉乘法，展示舍入不改变通过结果。源 change 误差暂定 0.01 元、pct 兼容误差 0.03 个百分点，均绑定计算版本，**尤其新 change 容差仍须真实供应商样本验收后才能启用**；没有硬编码涨跌停规则。

## 2. 文件与调用合同

- `industry_publication_quality.py`：`RecordedInputs`、`validate_and_aggregate()`，不联网、不调用模型。
- `industry_publication_repository.py`：`claim()` → `seal_recorded_inputs()` → `promote()`；`change_head()` 撤销/回退，`cancel()` 取消。写入口默认关闭，无公开 HTTP/聊天工具入口。
- `industry_publication_reader.py`：只读不可变汇总及事件，不扫描全部证券报价。按 cutoff 重建当时指针，available_at 取正式 promote 时间。
- `industry_market_brief.py`：新开关启用时读取 v2；v2 缺数据不偷偷退回 v1。默认关闭时保持原读路径。
- `chat_data_readiness.py`：有 v2 发布时补充 dataset、revision、目标/有效行业数和实际日期。
- `models/industry_publication.py` 及增量迁移：七表、外键、唯一约束、不可变触发器、发布事件与 head 原子性校验。

仓库接口示意，仅供未来受信任数据任务集成，**不是当前可运行的真实采集器或权限接口**：

```python
repo = IndustryPublicationRepository(
    session_factory, enabled=True, admission=archive_admission,
)
claim = await repo.claim(request_id, target_day, approved_spec_sha256)
if claim.should_collect:
    # 来源采集、私有归档、完整性核验和共享请求预算必须在此之前接入。
    publication_id = await repo.seal_recorded_inputs(claim, verified_recording)
    await repo.promote(
        claim, publication_id, environment="shadow", expected_generation=0,
        actor="operator:<internal-id>", reason="approved shadow acceptance",
    )
```

同 request_id 只回读登记，不再次授予采集；跨日期冲突也返回领域错误。相同 run 重复封存回同一候选；不同新 run 的输入版本按哈希复用，但**相同内容的新 run 仍可能生成新 publication revision**，本轮没有实现跨 run 的 publication 内容去重。

每数据集/日期最多三次、至少间隔十分钟，租约十五分钟。租约过期不等于进程死亡：恢复必须由操作方确认旧任务已停止，并提供 recovered_run_id；旧 fencing token 禁止继续封存/发布。未实现自动进程死亡确认、续租和超时调度器。影子复核超过租约后的正式发布流程仍需后续补齐，不能绕过过期校验。

## 3. 配置与迁移约束

新增默认值：

```dotenv
INDUSTRY_PUBLICATION_READ_V2_ENABLED=false
INDUSTRY_COLLECTION_V2_ENABLED=false
INDUSTRY_DATASET_KEY=sw2021_l1_pilot_eod_v2
```

第二个开关仅预留给后续 collector；当前 repository 仍要求内部调用方显式 enabled=True，没有后台启动或自动采集行为。

迁移链：`h2c3d4e5f6g7` → `i3d4e5f6g7h8`。不改变旧 shared_daily 表。repository 检查准确 schema，不能用 create_all 代替迁移。空 v2 数据库允许降级再升级；七表任一已有数据就拒绝破坏性降级。实际回退应保留 schema 和数据，通过发布指针/读开关与经验证的兼容镜像进行。

**旧 h2 镜像的严格就绪检查可能拒绝 i3 schema。** 尚未完成旧镜像启动和代理回切验收，不应把本迁移直接上生产，也不能称现有生产旧镜像已经是可用回退目标。

## 4. 证据、时间与安全

v2 继续生成严格 v5 行业证据：batch_id 映射 publication UUID，input_hash 为封存输入摘要，fetched_at 为输入最晚观察时间，published_at 为正式事件时间。不向 v5 scope 注入新字段，不改旧消息快照。

撤销 head 后，新读取消失；先前保存的答案和证据不重新采集或换成新版数据。跨账号回读仍被拒绝。服务器私有 raw_ref 不出现在聊天证据或 readiness 中。输入哈希可以从数据库保存的成员、报价行、主数据全集及元数据重新构造。

`RecordedInputs` 仅是内部录制输入合同：`completeness='verified'` 和格式正确的 verification_ref **本身不能证明供应商取全或文件真实存在**。可信归档的摘要核对、来源身份和完整性证明必须由后续任务准入层建立；禁止直接暴露给普通用户、RAG 文本或任意上传 JSON。后续操作接口必须验证真实 operator 权限；当前没有新增授权接口，也没有自动赋权。

本轮读者保留明确命名的 `legacy_four_calendar_days_compat_v2` 四个自然日兼容策略，**不是交易日历计龄**。expected_eod_trade_date、假期/盘中 freshness_state、最近失败阶段尚未实现，需独立冻结策略并回归。

## 5. 本机验证与复跑

测试使用合成录制数据、替代认证和临时 PostgreSQL 17 私有 Unix socket，没有真实行情或真实登录验收。

```bash
PYTHONPATH=backend backend/.venv/bin/python -m pytest -q \
  backend/tests/test_industry_publication_quality.py \
  backend/tests/test_industry_publication_transactions.py \
  backend/tests/test_shared_daily.py \
  backend/tests/test_industry_market_brief.py \
  backend/tests/test_chat_g2_data_and_replay.py \
  backend/tests/test_chat_data_recovery.py
```

事务测试要求专用隔离 PostgreSQL：沿用 `test_chat_review_r7.isolated_pg` 的私有 socket 和专用测试用户检查，不接受生产地址。复跑脚本和日志保存在本轮交付工件目录。完整结果以更新报告为准。Alembic 仅对本次 h2→i3 离线生成 SQL，并在隔离数据库执行空库往返、有数据拒绝降级；本轮未迁移生产。

## 6. 后续必须补齐

| 规格任务 | 当前交付程度 | 下一项必要验收 |
|---|---|---|
| IND-01 | 未实现真实 probe/新来源准入 | 响应结构、失败分类、可信归档、账号共享预算、真实接口权限及完整性 |
| IND-02 | 纯质量与九行业策略已实现 | 分类/主数据/成员有效期的正式供应商样本 |
| IND-03 | 模型、迁移、repository 已本机验证 | 兼容旧镜像、发布清单及数据回退演练 |
| IND-04 | 录制输入的登记/封存/发布核心已实现 | 真实 collector、market_closed、失败状态、续租/恢复及完整运行账本 |
| IND-05 | v2 快照读取及部分 readiness 已实现 | 交易日历时效、最新失败阶段及只读负载 |
| IND-06 | v5 映射、两协议、历史隔离已本机验证 | 同一候选真实登录、目标浏览器及旧页面兼容 |
| IND-07 | 未改任务、镜像或长期调度 | 请求额度、窗口、重试恢复、固定产物及真实回切 |
| IND-08 | 合成输入 + 真实隔离数据库验证 | 真实来源、九行业连续两个交易日、负载和独立业务验收 |
| IND-09/10 | 未扩围 | 全 L1 新契约、盘中和事件独立链路 |

数据源对照依据：[成员接口](https://tushare.pro/document/2?doc_id=335)、[SW2021 分类](https://tushare.pro/document/2?doc_id=181)、[日线口径](https://tushare.pro/document/2?doc_id=27)。本轮没有调用上述供应商接口，不对当前账号权限或实时数据完整性作结论。
