# 固定账号类型与安全授权

最新行为依据[系统管理简化契约](../../../../docs/design/system-management-simplification.md)。人工账号只有管理员和普通账号两类，数据库 `Identity.is_admin` 是当前唯一权威；新人工身份显式 `authz_mode=simple`。旧角色、绑定、委派和权限JSON保留历史事实，不影响人工当前权限，不重写旧运行接受快照。

## 当前能力与边界

`HumanPermissions` 集中定义两组固定能力，`AuthorizationReader(session).actor(identity)` 是认证、MCP、Worker及工具的实时读取入口：

- 普通人工账号固定拥有read、edit、review、publish、execute、data.read、connections.manage。
- 管理员在上述7项上增加identity.manage、accounts.read/manage、applications.read/manage、security.read/manage/audit.read，共15项。没有roles.read/manage；原业务版本、审核、发布及人工主体约束仍由原服务校验。

人工读取不访问历史角色表，也不与旧JSON合并；`Actor`、`/auth/me`、登录用户和账户详情公开 `is_admin`，兼容 `roles` 返回空数组。`session_id/auth_time/auth_methods/token_expires_at` 保持可信内部字段并排除序列化。静态 `IdentityService.actor` 的人工分支同样按is_admin固定能力；真实认证仍通过 `AuthorizationReader` 与会话复核。

服务身份继续独立使用legacy或roles模式，不能使用人工simple权限组。即使异常历史行的is_admin=true，Actor仍输出false并剥除全部人工管理及审核能力；旧角色服务授权只取当前启用的同租户service绑定，不能回退旧JSON。新内部service显式legacy、is_admin=false，不可创建人工主体、取得人工管理权限或用密码登录；应用专用凭据的协议由应用模块负责。

## 账户入口与参数

`/admin/riskcenter/accounts` 只列同租户人工账号，详情访问service或其他租户统一404；目录支持search、enabled、is_admin、mfa_enabled及有界limit/offset，items和total同谓词。默认25、最大100、offset最大100000；账号和MFA摘要批量投影，不逐账号查询角色。`/admin/riskcenter/roles`、`/admin/riskcenter/permissions` 及 `PUT /admin/riskcenter/accounts/:id/roles` 已关闭。

`CreateAccount` 输入username、display_name、is_admin（默认false）和operation_id，返回待激活账号与一次激活凭证，无长期公共初始密码。旧role_ids作为未知正文拒绝，不静默转换成管理员。`UpdateAccount` 输入display_name、expected_revision和可省略的is_admin；显式null无效。只有实际类型变化禁止本人操作，同类型重传或仅改显示名不撤销认证。类型变化使用稳定审计码 `security.account.type_changed`，记录前后布尔类型；纯资料更新仍为 `security.account.updated`。

开通/密码及MFA恢复沿用UUID operation_id与 `AccessOperation`，只持久化无秘密输入摘要。已完成的一次秘密响应不可重取，重复为 `OPERATION_ALREADY_COMPLETED`，同键异内容为 `IDEMPOTENCY_CONFLICT`。管理员可为其他账号签发密码重置凭证。本人改密须通过个人安全页验证当前密码和 MFA，向自己签发重置凭证返回 `SELF_PASSWORD_RESET_FORBIDDEN`。重置密码保留已启用MFA，不给予管理员目标JWT；受控MFA恢复只为同租户其他人工账号签发限定用途挑战，不再依赖已废弃的角色委派。部署恢复必须是当前有效is_admin人工账号，仍验证本人密码、修订、epoch和挑战用途。

## 原子状态、最后管理员与幂等初始化

`AccountService` 的写请求先锁租户 `TenantSecurityPolicy`，再复核当前人工能力、会话 sid、凭据代数、固定截止、会话认证方式及目标 CAS。完整管理员会话可直接执行管理操作。账号类型改变与审计、revision、epoch、会话/挑战/待确认因子撤销共事务，失败全部回滚；不会重置密码或关闭已确认MFA。此前未消费激活/恢复挑战也因epoch撤销，必要时由管理恢复重新签发。

最后管理员只按enabled、is_admin、human、READY、有密码且未临时锁定计算，INVITED或service不能作为后备。账号启停、类型变化使用同一租户锁，防止并发移除最后有效人工管理员；重新启用不恢复旧会话或凭据。CAS冲突409不覆盖草稿，自改类型403，最后管理员409。既有后台接受快照继续固定，仅与当前权限取交集用于撤权。

`AccessBootstrapService.ensure_admin(identity)` 是flush-only的受控部署入口。新管理员由 `IdentityService.bootstrap` 显式创建simple/is_admin=true，不再创建角色模板或委派。首次可信旧账号只用原唯一权威来源判断管理员资格：legacy含identity.manage/accounts.manage/security.manage之一，或roles当前启用同租户human角色有对应能力；不能拿已撤销角色或残留旧JSON合并恢复权限。转换提升epoch/revision，重复不重置；既有simple普通账号绝不通过再次初始化变回管理员。

## 认证与验证

人工access仍默认1小时，refresh及会话首次登录固定48小时，没有额外空闲强退或滑动续期。所有人工账号默认须完成第二因素验证，未绑定时仅提供最多 5 分钟的受限会话。仅显式本机开发模式可使用密码登录。管理员改密、任何账号关闭或更换已绑定验证器仍须验证当前密码及原动态码或恢复码。本地开发模式、密码及 MFA 恢复、CSRF 与签名边界见[会话说明](SESSIONS.md)。安全策略及匿名安全审计保持独立管理能力和受控读取，普通业务read不公开安全事件。

`tests/unit/test_simple_account_authorization.py` 验证固定能力不读角色、服务隔离、输入及初始化边界。`tests/integration/test_account_authorization.py` 使用显式 `AGENT_PLATFORM_ACCOUNT_QA_ENV_FILE` 的随机隔离租户，覆盖真实ASGI、账户类型、CAS/再认证、旧会话撤销、原子回滚、跨租户/服务目录隔离、一次凭证防重及最后管理员竞态。无配置时不触碰默认业务库；迁移、协议生成与SQL交付由主流程统一维护，本模块不在请求中迁移或建表。
