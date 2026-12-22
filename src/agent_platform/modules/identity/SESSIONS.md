# 身份、会话与 MFA

账户固定类型、安全策略及安全审计的接口与事务契约见 [授权管理说明](ACCESS.md)。

`IdentityService` 是 HTTP、MCP 和后台入口的认证门面。新人工登录委托 `SessionService`，人工授权统一由 `AuthorizationReader` 按当前is_admin读取固定能力，服务旧权限仍由其明确legacy/roles来源读取。所有主体公开身份仍为 UUID，同库关联为数字键。

认证入口以服务端 `bootstrap_tenant_id` 固定部署范围。现代Console JWT、显式启用的旧JWT和内部bzk都只定位本部署身份；即使两个部署共用数据库和签名配置，也不能交换凭据访问`/admin/riskcenter`、MCP或需要重新认证的部署命令。登录、refresh、MFA登录挑战及激活/密码重置消费同样限定部署；外部署凭据不能旋转或撤销原会话、提升epoch、消耗挑战或因子。已接受运行的Worker仍按其持久化可信租户上下文复核`AuthorizationReader`，不把部署认证范围套到接受快照上。

## 主要入口与数据流

管理员和普通账号使用同一登录规则。测试、生产和默认配置下，已绑定账号的密码验证成功仅返回短期 MFA 挑战。提交有效动态码或未使用的恢复码后才签发完整会话。未绑定账号只获得最多 5 分钟、无业务权限的绑定会话，须先绑定并验证新设备。

仅本机开发可在 API 环境设置 `AGENT_PLATFORM_LOCAL_DEV_SKIP_MFA=true`，将 API、管理台和认证来源限定为回环地址，重启后重新登录。本机密码会话记录 `local_password`，登录、刷新和 `/auth/me` 返回 `mfa_required=false`。关闭开关后访问和刷新均会被拒绝。Apollo 部署拒绝启用本机免验，并显式向子进程传入关闭值。

`mfa_enabled` 表示账号是否绑定验证器。升级前仅用管理员密码签发的 `admin_password` 会话无法继续访问或刷新，账号须重新登录。已完成密码及第二因素验证的会话沿用原截止时间。历史认证记录不变。

- `SessionService.login` 先预留账号和来源预算，读取密码摘要后释放连接，在有界线程额度内执行 Argon2，再锁身份复核摘要、epoch、停用与凭据状态。默认模式下，人工账号未绑定 MFA 时获得 5 分钟的零权限绑定会话，已绑定时须完成短期登录挑战。
- `verify_mfa`：身份、挑战及因子锁内检查。密码挑战300秒、最多3次；TOTP 采用 `cryptography` 的成熟实现，允许相邻时间步但拒绝已经消费的时间步；恢复码只存 SHA256 摘要且一次消费。失败计数提交后返回错误。
- `refresh`：锁顺序为身份、会话、刷新凭据、因子；每代摘要唯一且只能消费一次。旧代重放真实提交整组撤销与审计，再返回401；提交确认丢失为 `AUTH_RESULT_UNKNOWN`，客户端重新登录，不重发可能已消费的秘密。
- 人工账号在默认模式下重新验证时须提供当前密码和已绑定因子。首次绑定校验当前密码。只有真实验证更新 `auth_time`，活动接口按最小 60 秒间隔更新 `last_seen_at`。
- 首次绑定须提交当前密码。本机完整管理员会话可直接发起首次绑定。已有因子时禁止覆盖，确认新绑定须提交新验证器的动态码。所有账号停用或更换已绑定验证器时，须重新提交当前密码及原验证器动态码或未使用的恢复码。缺少证明返回 422，密码或因子验证失败计入认证失败窗口。密码正确但账号已解绑时返回 409。成功解绑与因子消费、旧恢复码清理、旧会话撤销和安全审计在同一事务提交。解绑后的会话不能超过原截止。强制 MFA 环境只签发短期绑定会话，本机密码会话仍限本机使用。原设备及恢复码均不可用时，按下文的独立恢复流程办理。
- `PUT /auth/password` 对管理员始终校验 `current_password` 和 `code` 或 `recovery_code`，本地模式同样适用。改密使全部旧设备失效。新密码按当前组织策略下限验证，最多 256 字符。激活和重置凭据限定用途与 epoch，只能消费一次，成功后需重新登录且保留 MFA。

`api/auth` 只做 HTTP、Cookie、CSRF 和输入输出适配。业务 API 始终要求显式 Bearer，仅 Cookie 不产生 Actor。`/me` 保持扁平响应；登录用户摘要包含当前账号类型、MFA状态及会话截止。所有新时间响应使用明确 UTC 时区。

## 期限和撤销

新签发的账号激活凭证和密码重置凭证有效期均为 24 小时。服务端按签发时的数据库时间计算 `expires_at` 并随凭证返回，消费时使用已保存的截止时间。升级前签发的凭证沿用各自原有的截止时间，已过期的凭证须由管理员重新签发密码重置凭证。

完整会话的 access 默认 3600 秒，refresh 与首次登录固定截止为 172800 秒，轮换不延长。Cookie Max-Age 为该截止的剩余秒数。每次认证重新检查 sid、epoch、身份、因子及当前人工账号类型或服务授权。旧版受限密码会话也仅可在最初创建后 5 分钟内完成绑定，超期需重新登录。校验、刷新及 Cookie 使用同一有效截止。

SSE 每轮读取重新认证原 Bearer，检查资源权限并在 exp/撤销后退出；等待期间不保留数据库连接。MCP 当前配置为无状态 HTTP/JSON，逐请求和工具调用复验，SDK AccessToken 使用真实 exp。登出不取消已受理业务任务。

## RS256 配置与轮换

新签发固定 RS256，`typ=ap-console-at+jwt`、`aud=agent-platform-management`。拒绝未知kid、远程jku/x5u、错误算法/用途、无效UUID及不完整时间声明。令牌不携带权限。`SigningKeyProvider` 供独立应用令牌复用密钥环，应用仍须固定自己的 typ、aud、必需声明和期限。

在受控现有目录执行以下本机初始化；路径为示例，实际密钥不得提交版本库：

```sh
python -m agent_platform.entrypoints.signing_key_init \
  --private-file /controlled/console-1-private.pem \
  --public-file /controlled/console-1-public.pem
```

命令使用3072位RSA、独占创建、私钥0600，不输出私钥也不覆盖文件。部署注入 `AGENT_PLATFORM_JWT_PRIVATE_KEY_FILE`、`AGENT_PLATFORM_JWT_PUBLIC_KEY_FILE`、`AGENT_PLATFORM_JWT_KEY_ID`，发行进程共用受控密钥文件。缺失或权限过宽明确503，不生成临时密钥、不降级算法。

通过 Apollo 提供私钥时，将完整的 PEM 文件编码成单行标准 Base64，写入 `AGENT_PLATFORM_JWT_PRIVATE_KEY_B64`，同时设置当前 `AGENT_PLATFORM_JWT_KEY_ID`。省略公钥文件时从私钥推导当前公钥。不得同时设置 `AGENT_PLATFORM_JWT_PRIVATE_KEY_FILE`，否则签发、验签均返回 503。Base64 不提供保密性，应按私钥限制配置的读取权限；同一环境的副本使用同一私钥，不同环境独立配置。

`Settings` 先读取进程环境，再合并 `.env` 中未被进程环境覆盖的字段。两个字段分别存在时仍会合并，因此切换到 `AGENT_PLATFORM_JWT_PRIVATE_KEY_B64` 后必须删除旧的 `AGENT_PLATFORM_JWT_PRIVATE_KEY_FILE` 和 `AGENT_PLATFORM_JWT_PUBLIC_KEY_FILE` 配置。签名服务检测到两个私钥来源时返回 `SIGNING_KEY_UNAVAILABLE`，提示“签名私钥不能同时配置文件和内联值”；两者都缺失时返回同一错误码并提示“请配置认证签名密钥”。错误只包含修正动作，不包含路径内容、Base64 或私钥正文。

API 生命周期启动会先解析唯一私钥来源，再核对当前 `kid` 的公钥文件或验证键映射；公私钥不匹配时以 `SIGNING_KEY_UNAVAILABLE` 失败退出，不创建数据库连接或接受登录。`/health/ready` 在组合模式复核 Worker 心跳，在所有模式复核平台数据库、Redis、schema 和认证密钥，任一依赖不可用均返回 503。schema 反射和密钥解析只在启动阶段执行一次。

本机预览统一使用 Compose 注入的 `AGENT_PLATFORM_JWT_PRIVATE_KEY_B64`，不在工作区 `.env` 保留私钥文件路径。修改来源后须重启 API、Worker、Beat 和 Vite，使所有进程读取同一份配置。

`AGENT_PLATFORM_JWT_VERIFICATION_KEYS` 为最多4个旧kid到公钥文件路径的映射。轮换使用新的不可变文件路径与新kid，滚动重启加载；旧验证键只保留部署确认的有限窗口。泄露键从配置移除并重启，缓存不会使未登记kid继续有效。业务凭据加密密钥与签名密钥分开备份。

## 浏览器和兼容边界

生产 `AGENT_PLATFORM_AUTH_COOKIE_SECURE=true`，refresh 为 `__Host-ap-refresh`、Secure、HttpOnly、SameSite=Strict、Path=/、无Domain。仅明确本机HTTP测试可设false，Cookie名称改为 `ap-refresh-dev`。

`AGENT_PLATFORM_AUTH_TRUSTED_ORIGINS` 必须配置完整可信本源；部署CORS/TLS/代理同源由宿主装配。`GET /admin/riskcenter/auth/csrf` 取得绑定当前刷新Cookie或登录引导的签名值。浏览器认证写操作要求精确Origin、Cookie与 `X-CSRF-Token`；登录/刷新成功更换绑定，响应返回新 `csrf_token`，前端只存内存。有效引导读取会复用，避免多标签GET彼此覆盖；跨标签刷新必须使其他标签清除CSRF缓存，并与认证写操作共享互斥。秘密响应禁缓存。

当前 `POST /admin/riskcenter/auth/logout` 是受限撤销入口：浏览器先验证精确Origin和当前Cookie绑定的CSRF，再仅按本部署租户内该refresh摘要撤销其所属会话，access过期也可退出。这个分支不建立Actor、不信任请求正文的sid/tenant，不返回JWT；其他Bearer也不能改变Cookie所属目标。仅未消费且未过期的当前refresh代可撤销；未知、已过期、已撤销或迟到的已消费旧代幂等返回204并清Cookie，不改变其他会话或轮换后的新认证状态。有效撤销与 `auth.logout` 审计原子提交，提交未知仍返回受控错误，不假称已退出。

无Cookie时，严格JSON CLI仍须有效人工Bearer并经原会话校验才能退出；浏览器无Cookie使用Bearer也仍需正常来源与CSRF。`/logout-all` 及其他认证动作继续经过完整Actor链，不接受过期或应用JWT。OpenAPI仅对当前logout标注Bearer可选；路径、请求正文（无）、204空响应均未改变。

浏览器所有认证写与refresh沿用同一个Web Lock，等待锁时复核本地身份代数，并在锁内重新取得绑定当前Cookie的CSRF。Cookie清除响应必须在该锁内完成后才允许新登录/轮换，以防迟到退出响应清掉另一身份的新Cookie；服务端无法对浏览器已经发出的Set-Cookie执行跨请求CAS。服务端只锁定Cookie实际所属会话，不让Authorization或正文选择另一身份。

无Origin、Fetch Metadata或Cookie的严格JSON CLI登录可得到仅access的兼容响应，不发refresh Cookie，绑定与业务访问沿用相同的认证要求。HS256 旧票据没有 sid 和第二因素记录，即使开启旧签名解析也不能取得人工管理或绑定权限。

旧 `agp_` 内部服务密钥只存摘要，`AGENT_PLATFORM_LEGACY_API_KEYS_ENABLED` 控制兼容；仅可用于仍支持内部服务身份的入口。管理台 /admin/riskcenter/ 要求人工身份。新应用身份和专用secret必须走独立外部token流程，不能经此旁路。

## 预算、错误与回收

`AGENT_PLATFORM_AUTH_WINDOW_SECONDS`、`AGENT_PLATFORM_AUTH_ACCOUNT_ATTEMPTS`、`AGENT_PLATFORM_AUTH_SOURCE_ATTEMPTS` 形成跨进程MySQL窗口，匿名来源只采用ASGI直连IP，不信任任意转发头。`AGENT_PLATFORM_AUTH_HASH_CONCURRENCY` 与 `AGENT_PLATFORM_AUTH_HASH_WAIT_SECONDS` 控制单进程Argon2资源；取消等待不会提前释放仍在运行的线程名额。部署总散列预算需乘进程数。最多20个有效会话，多出时撤销最旧会话。

凭据无效返回 401，受限绑定会话请求业务接口返回 403 和 `MFA_REQUIRED`。访问令牌过期返回 `AUTH_TOKEN_EXPIRED`。有效会话中二次验证的密码或因子错误返回 `REAUTHENTICATION_FAILED`，前两次失败允许原会话更正。密码及第二因素的错误共用 5 分钟账号失败窗口，第 3 次失败锁定 15 分钟并撤销全部会话和挑战。错误Origin/CSRF403，超额429，缺密钥/依赖不可用503。平台日志、审计和响应不回显密码、OTP、摘要或底层异常。API对新账号统一部署组织解析，兼容tenant字段不能任意切组织。

认证元数据保留窗口由部署者显式提供，受控运行 `python -m agent_platform.entrypoints.session_cleanup --retention-seconds <部署保留秒数>`。窗口至少3600秒，每次只处理部署租户最多100个过期会话并先删关联刷新/待绑定，挑战另有界清理；身份、因子配置和安全审计不在此删除。不自动清除默认/生产数据，不恢复撤销状态。生产吞吐和日志保留须另行按实际容量演练。

## 验证

`tests/integration/test_local_password_sessions.py` 用管理员和普通账号分别验证每次新登录、首次绑定及本机会话隔离，并检查旧管理员纯密码会话无法访问业务或刷新。

`tests/unit/test_session_security.py` 覆盖签名算法/用途/声明、缺密钥、CSRF及OTP。`tests/integration/test_human_session_security.py` 使用真实ASGI认证与隔离MySQL，覆盖固定截止/剩余Cookie、刷新并发和重放提交、提交确认丢失、散列期间撤权、完整双因素认证、激活单次消费及MCP撤销。与账户授权测试相同，必须显式设置 `AGENT_PLATFORM_ACCOUNT_QA_ENV_FILE=<隔离QA环境文件>`；缺少时跳过，不能回退日常 `.env`。测试用随机租户和隔离签名文件，不替换Actor依赖；完整产品、浏览器和生产容量证据由父任务分别记录。

`tests/integration/test_deployment_identity_boundary.py` 使用同库同签名的两个随机部署，通过真实ASGI覆盖三类Bearer双向隔离、刷新未消费/旧代重放均不能修改外部署会话、MFA登录及激活/重置凭据的部署绑定；所属部署正常消费仍成功。

## 全部因子遗失后的受限恢复

`POST /admin/riskcenter/accounts/{id}/recover-mfa` 复用 `ResetAccountPassword` 的期望修订、原因和一次操作标识。人工管理员须持有有效的完整会话，服务端复核当前 `is_admin=true`。目标须为同租户其他有效 READY 人工账号，恢复操作保留目标账号类型。

签发一次返回 `AccountMfaRecovery {recovery_token,expires_at}`，有效期固定300秒；数据库仍只保存摘要，审计标记 `source=management`。签发撤销目标旧会话、挑战并提升epoch，但不关闭MFA，不更改密码，也不给管理员目标JWT或恢复码。

目标在 `POST /admin/riskcenter/auth/mfa/recover` 提交 `RecoverMfaCommand {token,password}`，需专用未消费凭据和本人当前密码。服务端复验部署租户、身份、用途、epoch、固定期限和最多三次尝试，错误密码扣次数但不消费凭据。成功原子关闭旧因子、清除旧恢复码、消费挑战、提升 epoch 并撤销旧会话，仅返回 `{completed:true}`。目标须重新登录，按账号类型和部署模式完成后续绑定。

若唯一有效管理员无法验证当前密码，又无有效的密码重置凭证，产品内没有自助重设密码的路径。部署 MFA 恢复仍需当前密码。应由对应环境负责人核验账号归属、保全审计和入口日志，并按组织授权的流程处理账号恢复。密码与一次性凭证均不应进入工单正文或聊天。

最后管理员遗失全部因子时，受控主机可运行 `python -m agent_platform.entrypoints.mfa_recovery`。该入口只读取明确的进程配置，使用 `AGENT_PLATFORM_MFA_RECOVERY_PASSWORD` 提供目标当前密码，不能从命令行传密码。必须指定本部署有效人工管理员公开UUID、`--expected-revision`、`--reason`、`--operation-id` 和 `--output`。示意参数使用合成UUID，非生产恢复指令：

```text
python -m agent_platform.entrypoints.mfa_recovery --account-id <管理员UUID> --expected-revision <当前修订> --reason <受控恢复原因> --operation-id <新操作UUID> --output <现有受控目录内的新文件>
```

部署入口仍需当前is_admin管理员身份及 `accounts.manage`，拒绝服务、其他部署、停用、非READY或过期修订；审计 `source=deployment`。它与HTTP共用挑战、epoch、防重和提交语义，只将短期恢复凭据写入 `O_EXCL/0600` 新文件，stdout仅完成状态，不覆写既有文件。签发后MFA仍启用，公共消费入口仍须目标当前密码。秘密由受控渠道交付，消费后清理输出文件和调用方环境中的临时密码；不要将其纳入Git、日志或截图。提交/文件写入失败可能结果未知，保留空文件作核验提示，不自动再签发。

`tests/integration/test_mfa_account_recovery.py` 使用显式隔离QA配置，真实覆盖上述ASGI边界、并发与提交确认丢失、CLI文件权限和不覆写；只对合成管理员演练，不操作日常管理员。
