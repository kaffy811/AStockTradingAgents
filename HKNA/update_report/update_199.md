---
目前完成的工作汇总：

已完成

1. A1 · 关闭动态英文与原文回退
   - 当前候选只接受 `DYNAMIC_ENGLISH_MODE=off`。译文 API 保留原批次顺序、重复项和响应形状，原样返回英文直通项，需动态翻译的项返回不可重试的 `TRANSLATION_DISABLED`。能力接口使用 `en-original-v1` 和 `Cache-Control: no-store`。
   - 翻译请求和新闻路径已退出旧任务、模型和译文缓存的在线路径。旧 `en-v2` 记录可留存。页面使用现有词典和受控静态规则，未验证财务正文保留原文并标识。Markdown、Excel 和打印共用展示判定，Excel 数值单元格继续保持数值类型。
   - 真实隔离 PostgreSQL 预填反向财务译文后复跑 12×32 项、显式重试和英文新闻，模型调用与新缓存写入均为零。Chrome 157 通过生产包报告原文、Markdown 下载和打印，使用替代 API。Excel 用 SheetJS 复验原文、语言说明和数值类型。 [译文 API](../../backend/app/routers/localization.py) · [统一前端展示](../../frontend/src/utils/englishPresentation.js) · [隔离库复现](../../backend/tests/test_original_english_release.py)

2. A2 · 发布门禁与数据保留
   - 发布控制器使用固定镜像及提交标识，按顺序执行恢复预检、起止 Alembic 版本验证、一次迁移、私有候选就绪、Google 认证与业务冒烟。开启财报 RAG 时核对指定证券、报告和事实出处。旧镜像须关闭动态英文，并在切流前回读候选提交的轮次和证据。
   - 代理切流后核对实例、轮次与证据哈希，异常则回切旧镜像并再次回读。控制器保留已迁移结构和新增数据。严格就绪检查拒绝 DB 不可用、版本不符、缺表、轮次唯一约束失效、证据触发器缺失或被停用、必需 Redis 不可用等情况。
   - 生产和 staging 强制关闭自动建表。staging 的环境文件及前端回环绑定已验证，私有发布前端仅绑定回环，候选的 `backend` DNS 别名仅存在于其专用网络。 [发布控制器](../../scripts/release_gate.py) · [严格就绪](../../backend/app/core/release_readiness.py) · [清单与目标环境配置](../../docs/deployment_docker.md)

```mermaid
flowchart TD
    A["旧服务继续接流"] --> B["镜像、恢复点和数据库版本"]
    B --> C["一次迁移并核对结构"]
    C --> D["启动私有候选"]
    D --> E["严格就绪、真实认证和业务冒烟"]
    E --> F["旧镜像回读候选提交的轮次和证据"]
    F --> G["切流并核对公共入口"]
    G -->|异常| H["回切旧镜像并复验同一数据"]
```

3. 本地验证与放行范围
   - 后端定向 110 通过、26 项环境用例跳过。隔离 PostgreSQL 95 项通过，两套测试有重叠。新建的私有 PostgreSQL 从空库迁移至 `u9v0w1x2y3z4`，经发布前检查后升级至 `v0w1x2y3z4a5`，通过候选结构检查。
   - 前端 85 文件、861 通过。停用旧翻译轮询后更新了对应回归。生产构建通过，有既有分块体积告警。生产等价 Compose 配置经 CLI 静态解析。
   - D01 注入迁移退出 42、迁移超时、前后版本不符，均没有启动候选、切流或停旧服务。D02 使用真实隔离 PostgreSQL 注入结构故障，使用 Redis 替代件模拟必需 Redis 不可用。认证冒烟失败和切流后故障用替代代理复验了阻断和回切。
   - 本机 Docker CLI 可用，daemon socket 不可用。D03 的固定镜像启动、目标 HTTPS 代理、真实 Google 登录、真实供应商证据及实际回切仍待验。B 交付的共享预算、可信事实英文模板和动态英文重启条件仍待开发验收。当前继续暂缓上线。

工作树基线 `release/demo-staging@e457475`。以下为本轮主要交付文件 SHA-256。

```text
a33d340db9965a5e6e857088b28ac3ada24468c1cec09c67f91c221ddd9a0ec4  backend/app/core/config.py
91c94a6e91236126b5f52837295180481527d4392daf6634bde347c46ee03102  backend/app/core/release_readiness.py
cd46aeff77b0dc911e1425e7b86b8e1e0178be7e7c2e71791d5cf39ceaef1806  backend/app/core/startup_validation.py
7be08f6f11b61f8d61804084f6609eb451b9f0be5668182a19ee4be6f855becf  backend/app/main.py
1ebb3ab094d8977429cf4bc78df91cb410d6c09ffcac857f38f25a6a322b1bf8  backend/app/routers/health.py
13dab02e981b95199a6258ff0878825b83f6147c0bb1acb36792d64283f6ec97  backend/app/routers/localization.py
88cdee5370ada52a1f9126267e2af7eddf181f8267e627b63ae2e6d3a15ff235  backend/app/routers/stocks.py
720c9ffe7a5b7049c57695bfb50f4d7a4ff41ee803888613453951db16d42f05  backend/app/services/english_localization_service.py
f0c1cdbd0b0f77a2758ea6a7cf97d80d19a701bf1951512a5659a6700bc1d0bf  backend/tests/test_original_english_release.py
86bed79158c1ac33a22fb07a6c78eb5f6a57b814a6ff053217b8466e26b788cf  backend/tests/test_release_gate.py
8faf50e00d757bf4e140873ceb950736d6c408070f27bc615110f81a16e29339  backend/tests/test_release_readiness.py
8f321d2c760e0fdc1617e7dfbb5d1b7a2b4843b695d1ef84bdc5b00fa788444f  docker-compose.yml
0abe73abfac43dbc64af3bb2cfec03bd29bb065901b8231000f161fa8a9aad7f  docker-compose.staging.yml
59ebf8475b3eed9c55248ff3a1833735b7654546e708f02a55ca98ed78c09a81  docker-compose.release.yml
7d9d15b38988bf516dd61f78a339dc0d7fbc2459e1d33488ebfc1abf8b94cc0a  backend/Dockerfile
a768a211ce548a95fdcc28cd09b75aee3233740686d528d1e3af6f3076e83e73  frontend/Dockerfile
9ea256bb7a3dd582b7f400df81157562f61d097dd00065e10b42902280c2960f  frontend/src/App.vue
fd0fb3f63545eb175e48906a9440061f67da2404959a877520ff446dc83e77a2  frontend/src/components/LocalizedText.vue
71d2c4ede1448391a169899584b7fdc88e4141182b85baa8c264ec7b48ced57d  frontend/src/utils/englishPresentation.js
3e05fd05155a63bcba0f8a144882839fe4447befb042a183547e071e6b611424  frontend/src/utils/exportFundamentalsExcel.js
7c524dbc91ad5bf616735bba9ab0538f73e4b6b84b0bf79c0f560eccf715b595  frontend/src/views/PrintReportView.vue
b224ad7119258b19d5be2031a759995fac20727bbabff3388e6ee1b444d759b4  scripts/deploy_smoke_check.sh
ec7fe87fc1ddb17f9856594d39d25d3afc33e03f791a80026612b8bce6994fb9  scripts/release_gate.py
```

---
下一步：你需要操作

第一步：按 [部署清单契约](../../docs/deployment_docker.md) 准备隔离环境清单、固定镜像、可兼容回读的旧镜像和真实 Google 冒烟账号。使用 `bash scripts/deploy_smoke_check.sh /absolute/path/release-manifest.json` 执行 D03。

第二步：记录真实代理上的切流前后实例、迁移起止版本、认证冒烟、供应商证据及回切后的轮次和证据哈希。完成后独立复评 A 交付。

第三步：按 [三项 P0 技术开发契约](../docs/suggestion/suggest18.md) 完成 B01 至 B03，再决定是否启用动态英文。
