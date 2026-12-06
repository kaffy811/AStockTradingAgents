---
目前完成的工作汇总：

已完成

1. S19-01 · 发布续跑与迁移检查点
   - 发布控制器在迁移和切流前持久记录检查点。用同一清单加 `--resume` 续跑，核对旧版本公共入口、记录的清单与运行配置、固定镜像、候选实际结构和已有私有容器。迁移已提交时只核验结构。未确认的迁移仅在原 head 已确认且原迁移容器已退出时允许重试。
   - 本机 Compose CLI 证实服务哈希忽略 `env_file` 的值。控制器额外使用解析后的运行环境计算指纹，并在复用容器前核对实际环境。持久记录只含指纹、发布 ID、迁移容器名和阶段。
   - 注入迁移应答丢失、候选部分启动失败及认证失败。用新的控制器实例读取同一检查点并续跑，每个已提交场景均只执行一次迁移。异项目容器、配置变化、迁移容器仍存在和候选结构异常均阻断续跑。 [发布控制器](../../scripts/release_gate.py) · [故障注入](../../backend/tests/test_release_gate.py)

2. S19-02 · 回切结果与公共流量独立核对
   - 无论回切钩子成功、失败或超时，控制器都从公共入口进行三次独立无 Cookie 探测。输出记录原故障、钩子结果、观察到的版本和证据回读。旧版本接流且相同轮次和证据可回读时才确认回切。
   - 候选仍接流、混合流量、探针不可用或旧版证据无法回读时保留待核对检查点，同一公共目标的下一次发布被阻断。故障注入已覆盖钩子报错但切回成功和钩子超时后候选仍接流。
   - 本地三次探测用于观察该控制机看到的公共上游。目标环境仍需用真实代理验证路由与回切。 [回切和公共核对](../../scripts/release_gate.py)

3. S19-03 · 生产部署入口
   - README、部署指南、服务器指南、手动验收指南和基础 Compose 注释统一指向固定镜像和清单控制器。直接 Compose 构建、启动和迁移放入隔离开发流程。主指南说明持久状态目录、续跑条件和幂等回切钩子。 [生产发布和续跑](../../docs/deployment_docker.md)

4. 本地复验
   - 后端定向 114 项通过、9 项环境用例跳过。隔离 PostgreSQL 95 项通过。命令行参数、Python 编译、Shell 语法及 Compose 配置解析通过。
   - 本机 Docker daemon socket 不可用。故障注入使用替代容器命令和代理结果，D03 的固定镜像、真实 Google 登录、目标代理、切流及回切尚待验收。候选暂缓上线，动态英文保持关闭。

工作树基线 `release/demo-staging@e457475`。本轮文件 SHA-256 如下。

```text
a26006b73ae71c9970654f6c405b74665dd0366bbe1d01819bc70ccbe904cc28  scripts/release_gate.py
ec788daa62432a63a91bea2751fbfba21d98992d772f27b35f29353bf722e429  backend/tests/test_release_gate.py
1b412ce89300deb419e68859fcf052a8cc9aea1abcb5a2bd2469e3208b75d989  docker-compose.yml
e44a1a9fb01c3649d7138fe96cbbac0d85e1515cb744ff046537872ea4441a4f  README.md
f07abcec836bda01d54a66e3ac4ebfb49edac65fbb1a0a170266b3472c79e800  docs/deployment_docker.md
4a03b056b047c70b1c48a37a21601c466dd4fa890f41e40219ec0d20bf16b6dd  docs/deployment_guide.md
a2752b49c59b87c48885313f3ca2a1cddbfd1b53baa09855867caac1a764877c  docs/server_deployment_guide.md
ef3acaff1779eef4e2f14baf3813e8619ded44f5193cd3eb9050191d23eca9cd  docs/manual_product_test_guide.md
```

---
下一步：你需要操作

第一步：按 [发布清单和持久状态契约](../../docs/deployment_docker.md) 准备隔离 D03 控制机和固定镜像。在目标隔离环境运行 `bash scripts/deploy_smoke_check.sh /absolute/path/release-manifest.json`。

第二步：注入迁移后启动或认证失败，保持原清单与运行配置，执行 `bash scripts/deploy_smoke_check.sh --resume /absolute/path/release-manifest.json`。核对迁移仅提交一次、旧服务持续接流，以及恢复后的轮次和证据哈希。

第三步：使用真实代理演练回切与钩子失败。记录公共入口实际版本、认证和证据回读，完成 D03 独立复验后再决定放行。
