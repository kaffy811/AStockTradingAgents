# 邮箱验证码登录

邮箱登录面向邀请测试，默认关闭。开启后，登录页并列显示「Google 快速登录」和「其他邮箱验证码登录」。`gmail.com` 和 `googlemail.com` 地址使用 Google。其他邮箱表单使用本站接口，Google 脚本加载失败时仍可使用。旧密码、注册和邮件验证入口继续返回 410。

## 配置隔离环境

1. 使用现有发布门禁和固定镜像，将数据库迁移到 `w1x2y3z4a5b6`。迁移只新增可空的唯一登录邮箱列，现有账号无需补数据。先以 `EMAIL_LOGIN_ENABLED=false` 启动候选并验证原 Google 登录。
2. 配置已验证的发信地址。新入口支持 `smtp`、`resend` 和 `sendgrid`。SMTP 使用隐式 TLS 和证书校验，默认端口 465。API 服务商使用 `EMAIL_API_KEY`。发信授权码与密钥只写入后端运行配置。
3. 以逗号分隔填入 `EMAIL_LOGIN_ALLOWLIST`，例如 `tester@qq.com,tester@163.com`。用 `openssl rand -hex 32` 生成独立的 `EMAIL_VERIFICATION_HMAC_SECRET`。发送和验证依赖可用的 Redis。按实际部署配置可信反代地址 `TRUSTED_PROXY_IPS`。
4. 在隔离环境设 `EMAIL_LOGIN_ENABLED=true`。从大陆网络分别测试 QQ 和 163 收件、验证码登录、刷新、过期、重放及 Google 脚本不可用场景。发件域名按供应商要求完成验证，并检查垃圾邮件投递。现网开放前应完成上述验收。

```dotenv
EMAIL_LOGIN_ENABLED=true
EMAIL_LOGIN_ALLOWLIST=tester@qq.com,tester@163.com
EMAIL_LOGIN_GLOBAL_SEND_HOURLY_LIMIT=60
EMAIL_PROVIDER=smtp
EMAIL_FROM=noreply@mail.aastock.cloud
EMAIL_SMTP_HOST=smtp-relay.brevo.com
EMAIL_SMTP_PORT=465
# EMAIL_SMTP_USERNAME uses the SMTP Login shown in Brevo.
# EMAIL_SMTP_PASSWORD and EMAIL_VERIFICATION_HMAC_SECRET are injected privately.
```

## 账户与限流

- 名单中的新邮箱验证后创建普通账户。系统只用已绑定的登录邮箱识别账号。已有主邮箱相同会返回账户冲突，管理员账户只能用 Google 登录。
- 已有普通 Google 账户使用 Google 重新登录，在 10 分钟内进入「我的」，用名单内邮箱完成绑定。绑定保留账户 ID、Google 身份、主邮箱、聊天、报告及自选。首次绑定后，换绑由管理员单独核实。已没有 Google 访问条件的旧账户通过人工核验流程处理。 [账户迁移流程](GOOGLE_ACCOUNT_MIGRATION.md)
- 验证码 10 分钟有效，60 秒后可重发。一次验证码允许最多 5 次错误尝试。服务还限制每个邮箱、IP 和全局的发送次数。Redis 原子验证并消费验证码。若消费后遇到数据库异常或响应丢失，等待重发后用新验证码继续。发信接口对名单外地址返回同形回执，实际发送次数为零。
- 关闭 `EMAIL_LOGIN_ENABLED` 可停止新的邮箱登录和绑定。保留迁移及既有绑定数据。已签发的普通会话仍由现有会话与停用账户规则处理。回退镜像时按发布门禁验证旧版仍可读取已有数据，正式环境保留新增列。
