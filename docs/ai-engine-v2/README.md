# 盘晓 AI 引擎技术交付包

先读 [完整技术规范](盘晓AI引擎详细技术规范与自动化评测方案.md)。本目录不导入或修改生产应用，不连接数据库、模型或行情服务。

## 五模块导航

1. 规范 §2：主数据L1、六意图L2、消歧、多轮熔断与状态机。
2. 规范 §3：来源准入、正反召回、冲突规则、PIT、Context预算。
3. 规范 §4：完整Schema、语义许可、占位符、校验与安全流式交付。
4. 规范 §5：生产System Prompt、两组完整Few-Shot与渲染结果。
5. 规范 §6：九场景120条用例、pytest断言、应用门禁与独立Judge。

## 离线复跑

在仓库根目录使用已有后端虚拟环境（Python 3.12 / Pydantic 2 / pytest）：

```bash
backend/.venv/bin/python docs/ai-engine-v2/reference/contracts.py
backend/.venv/bin/python docs/ai-engine-v2/reference/build_examples.py
backend/.venv/bin/python docs/ai-engine-v2/reference/build_eval_matrix.py
backend/.venv/bin/python -m pytest docs/ai-engine-v2/reference/test_contracts.py -q
```

生成物均已附带。参考包的运行仅需Python、Pydantic与pytest；无需安装模型SDK或联网。实际服务接入时需锁定生产依赖版本，不能把此说明当成对现有应用的升级要求。

## 当前验证范围

- 34项离线契约测试通过，包括两组完整JSON输入输出的校验与渲染。
- 120条是带预期的应用用例定义，**尚未针对真实应用执行**。
- 参考包中的证券与行业数值均为合成夹具，不能用于真实分析或写入正式发布数据；默认校验拒绝 `fixture_only=true`，仅离线示例/测试显式允许。
- 未进行实际token量验证；本机tokenizer词表未缓存。上线前须预置所选供应商tokenizer，并对完整实际请求计数，超限应在发送前拒绝或降级。
- 未进行模型、Judge、供应商、真实登录、负载、两个交易日或部署验证；未修改开关或预算。

## 应用验收接入

由研发建立隔离数据夹具与应用适配器，按 `eval/cases.json` 从实际API/DB/SSE/账本生成observations，再执行：

```bash
backend/.venv/bin/python docs/ai-engine-v2/reference/eval_gate.py \
  --observations artifacts/ai-engine-v2/application-observations.json
```

缺回执、混合候选、缺P0计数、漏用例或预期不符均不得放行。此命令不主动生成回执，也不会调用付费服务。完整Schema位于 `schemas/`，完整样例位于 `examples/`。

## CI接入示例

以下是流水线逻辑，接入现有CI时补固定Python依赖、隔离PostgreSQL、应用启动和实际适配器命令，不应原样复制虚构命令：

```text
contract job:
  校验生成Schema/示例与版本库无漂移
  跑reference/test_contracts.py
integration job:
  启动隔离应用、数据库与供应商stub
  执行全部120条夹具；收集API、DB、SSE、账本trace及摘要
  eval_gate.py --observations <真实回执文件>
release job:
  固定候选+配置；验证所有回执属于该候选
  P0零错误、相关性与成功率达标、负载与回切通过
  获准后才进行真实影子及交易日观察；各能力分别放行
```

本轮不提供伪造的应用适配器或全绿回执；没有对应工程集成时，release job应阻断。
