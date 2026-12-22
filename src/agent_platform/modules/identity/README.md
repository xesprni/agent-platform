# 身份与安全

HTTP、MCP和后台入口复用 `IdentityService` 及统一权威授权读取。人工认证状态、固定账号类型和旧服务凭据保持明确用途，平台持久化全部使用ORM与最新完整建表SQL。

- [固定账号类型与安全策略](ACCESS.md)：授权模型、受管理账号流程、管理不变量及验证。
- 管理员和普通账号的登录与改密要求、会话期限、CSRF 和签名配置见[人工会话与 MFA](SESSIONS.md)。

## 个人主题

管理台使用当前人工会话的 Bearer 令牌访问 `/admin/riskcenter/auth/me/theme`。GET 返回 `revision` 和完整的 `preferences`。首次读取和旧账号均使用修订零的系统默认主题。PUT 带上次读取的 `expected_revision`，例如以下首次保存请求。

```json
{
  "expected_revision": 0,
  "preferences": {
    "mode": "system",
    "palette": "ocean",
    "font_size": "large",
    "layout": "wide",
    "density": "comfortable"
  }
}
```

账号及租户由认证上下文确定。主题服务在同一 MySQL 事务内锁定账号、检查主题修订并保存完整快照。成功返回新修订，其他设备再次读取即可恢复。两台设备同时保存同一修订，后提交的请求收到 HTTP 409 和 `THEME_REVISION_CONFLICT`。客户端需重新读取后再提交。会话失效返回 401，服务身份返回 403，字段不完整或预设值无效返回 422。

枚举与默认主题在[主题契约](theme.py)定义，通过 OpenAPI 提供给管理台。人工身份鉴权及多设备并发覆盖见[个人主题集成测试](../../../../tests/integration/test_account_authorization.py)。已有数据库的升级步骤见[数据库交付说明](../../../../sql/README.md#已有账号的个人主题升级)。
