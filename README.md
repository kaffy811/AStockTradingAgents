# AStockTradingAgents

A 股多 Agent 股票研究系统，当前网站：https://aastock.cloud 。

本次同步保存了 2026 年 11 月 29 日从实际运行容器恢复的生产版本。
生产发布标识：e84f51be90b3de913a9d6b2af549f772c7e99866 。
这是运行镜像的发布标识，不是本次 GitHub 恢复提交的哈希。

## 文件与来源

| 路径 | 内容 | 与线上版本的关系 |
| --- | --- | --- |
| backend/app、backend/alembic、backend/scripts | 从运行容器提取的 Python 源码与迁移 | 逐文件 SHA256 核对一致 |
| backend/pyproject.toml、backend/uv.lock、backend/alembic.ini | 运行容器内的依赖与迁移配置 | 逐文件 SHA256 核对一致 |
| frontend/runtime | 从运行容器提取的 HTML、JavaScript、CSS、图片等发布文件 | 逐文件 SHA256 核对一致 |
| frontend/nginx.conf | 运行前端容器的 Nginx 配置 | 直接提取 |
| frontend/source-reference | 2026 年 11 月 13 日归档中的 Vue 源码 | 仅供参考，未证明与当前前端发布文件一致 |
| backend/tests、scripts 与其余既有文档 | 归档或原仓库中的开发材料 | 不作为当前生产版本的证明 |

## 恢复范围说明

**当前前端的完整原始 Vue 源码尚未恢复。** 已准确保存可运行的生产前端发布文件；
不能声称从 source-reference 重新编译就会得到线上版本。frontend/Dockerfile 直接使用 runtime，
不会编译参考源码。其余归档中的构建说明和旧功能文档可能与当前生产版本不同。

后端源码已恢复，运行配置与数据另行管理。本次未导出 .env、API 密钥、数据库、
用户报告、账号数据、私有日志、生产凭据或私有验收记录，也未改变网站运行状态。

## 校验

在仓库根目录执行：

    python3 scripts/verify_production_snapshot.py

production-snapshot.json 记录生产文件的 SHA256 和来源。
production-verification.json 记录与实际运行容器独立比对的结果。
本次核对 577 个后端文件、692 个前端文件，965 个 Python 文件通过语法解析。
这是代码备份与一致性检查，不是完整业务回归或重新部署验收。

## 构建说明

后端 Dockerfile 使用恢复的锁文件与生产启动器；前端 Dockerfile 使用已保存的生产发布文件。
如需在其他环境运行，必须自行配置独立的数据库、Redis、域名、认证和模型服务凭据，
并先在隔离环境验证。示例环境文件只包含配置样例，不能代替生产配置。

原项目说明保存在 docs/README.before-production-sync.md，保留作历史参考。
