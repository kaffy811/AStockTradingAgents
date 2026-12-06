---
目前完成的工作汇总：

已完成

1. Google 快速登录与其他邮箱验证码登录
   - 登录页保留 Google 快速登录，启用邮箱功能后并列显示「其他邮箱验证码登录」。Gmail、Googlemail 从验证码入口提交时会收到 Google 登录提示。QQ、163 等其他邮箱由准入名单控制。邮箱入口不依赖 Google 脚本。 [登录页](../../frontend/src/views/LoginView.vue#L15) · [邮箱验证接口](../../backend/app/routers/auth.py#L110)
   - 邮件支持 SMTP 隐式 TLS、Resend 和 SendGrid。验证码有效期 10 分钟，重发间隔 60 秒。按邮箱、IP 和全局限流，Redis 原子校验并消费。名单外请求不实际发信，旧密码与注册接口继续停用。 [验证码服务](../../backend/app/services/email_login.py#L77) · [邮件发送](../../backend/app/services/email_sender.py#L153)

2. 已有普通账号绑定
   - 用户重新用 Google 登录后，可在 10 分钟内进入「我的」绑定一个名单内的非 Gmail 邮箱。绑定后登录返回同一账户 ID。相同邮箱碰撞需要人工核实。管理员维持 Google 入口。PostgreSQL 串行化邮箱所有权检查，并以唯一约束防止重复绑定。 [账户绑定](../../backend/app/services/email_login.py#L147) · [数据库迁移](../../backend/alembic/versions/2026_11_09_0002_email_login_address.py)

3. 本地验收
   - 后端认证定向 117 项通过，使用隔离 PostgreSQL、真实 Redis 和替代发信。覆盖 Gmail 分流、名单、验证码过期及并发重放、全局限流、Google 近期登录校验、保持账户 ID、同邮箱冲突和并发所有权。 [认证回归](../../backend/tests/test_email_login.py)
   - 前端全量 870 项通过，生产构建通过。组件测试在 Google 加载未返回时完成邮箱登录。新迁移 `v0w1x2y3z4a5 → w1x2y3z4a5b6` 的真实库往返和离线 SQL 检查通过，往返保留已有账户。全历史从 `base` 生成离线 SQL 时，旧初始化迁移依赖数据库结构检查，仍需用在线方式初始化。
   - 邮箱功能默认关闭。本轮未部署、未操作生产库。真实发信配置、QQ 和 163 收件及大陆网络浏览器验收仍待完成。

---
下一步：你需要操作

第一步：按 [邮箱登录配置](../../docs/EMAIL_LOGIN.md) 准备后端发信账户，填写 `EMAIL_LOGIN_ALLOWLIST` 和独立的 `EMAIL_VERIFICATION_HMAC_SECRET`。

第二步：在私有候选按发布门禁应用 `w1x2y3z4a5b6`，先核对原 Google 登录，再开启邮箱入口。在大陆网络实测 QQ、163 收件、登录、刷新和旧普通账户绑定。

第三步：私有候选通过后按固定镜像流程放行。需要暂停邮箱准入时关闭 `EMAIL_LOGIN_ENABLED`，保留迁移和现有绑定数据。
