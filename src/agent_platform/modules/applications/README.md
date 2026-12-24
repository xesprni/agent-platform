# 应用长期凭证与开放接口

应用提供策略执行、本应用运行读取及显式授权的 [A2A 角色任务](../../../../docs/a2a-bots.md)。管理员创建应用后颁发一把长期凭证，调用方直接使用 `Authorization: Bearer <credential>`；无需OAuth换票、scope、逐策略/字段授权或用户配置预算。凭证只在首次签发显示，后续仅能查元数据或禁用。

## 模块入口与信任边界

- `ApplicationService` 通过 `AccessGuard` 在租户安全锚点内复验管理员权限和当前会话。创建专用service Identity时明确使用 `legacy` 权限源及固定 `execute/data.read`，不继承人工 `simple` 模式，也不把负责人的人工能力交给应用。
- `ApplicationAccessService.authenticate` 只接受 `bza_` 前缀的高熵随机凭证，唯一摘要复用现有 `ApiKey`。摘要定位及共享 `current` 复核都固定 `settings.bootstrap_tenant_id`；同库其他部署的有效凭据也返回401，不接受运行或扣除应用/租户业务桶。未认证请求仍计入全入口防滥用预算。应用、凭证、ApiKey和专用service都须当前有效；不缓存正向授权，不接受人工JWT、旧应用JWT或bzk内部服务密钥。
- 可信 `ApplicationCredentialProof` 只在服务端传递应用/凭证公开UUID及摘要。接受与读取调用 `current(proof)` 重新复核；业务正文不能覆盖tenant、actor、摘要、模式或预算。新请求使用内部默认 `ApplicationBudgets`，旧可调预算JSON只作历史兼容投影。
- `ApplicationEvaluationService` 复用 `RunService.accept_evaluation` 和可信路径目标，固定同租户已发布版本。Run、应用归属、显式结果模式、内部预算、固定deadline、派发意图与审计同事务接受。
- `ApplicationExecutionGuard` 在Worker领取后及外部来源实际借用前复验当前应用、service、未删除且仍有发布版本的策略、接受快照和deadline。`PoolRegistry` 在来源门禁与池名额等待之后、交付资源之前再次检查；拒绝会归还已取得的门禁。

凭证可访问下表中的业务入口。它不能成为 `/admin/platform` 后台、MCP、通用 Agent 或人工会话身份。

| 方法与路径 | 行为 |
| --- | --- |
| `POST /rpc-api/platform/policies/{policy_id}/evaluations` | 仅接受同租户已发布策略，202与Location表示持久接受，幂等重取仍不返回result |
| `GET /rpc-api/platform/evaluations` | 分页查询本应用正式RULE/ONLINE运行摘要，过滤/计数使用同一租户及归属条件 |
| `GET /rpc-api/platform/evaluations/{run_id}` | 仅本应用固定归属，返回状态和业务结果，失败只给稳定分类 |
| `/rpc-api/platform/a2a/bots/{bot_uid}` 及其卡片、任务子路径 | 按角色应用名单鉴权，JSON-RPC 与 REST 使用同一应用、租户和全局并发门，具体方法见 [A2A 接入](../../../../docs/a2a-bots.md) |

旧 `/oauth/token` 和 `/open/v1` 路径不再登记；应用 `grants`、`budgets`、`policy-options` 的公开管理入口已移除。历史表、JWT结构、scope和有限投影解释器保留，避免改写历史事实。

## 颁发、禁用和历史截止

颁发请求只有 `{name,operation_id}`。不接受 `expires_in_seconds`、`rotation_grace_seconds`、scope或可信身份字段。新凭证及响应 `expires_at=null`，不自动禁用其他凭证，不配置轮换窗口；保留最多两把当前有效凭证的内部资源上限。需要颁发更多时先显式禁用一把。签发与禁用仍提升Application.revision。

`CredentialIssued` 继续返回 `credential/client_id/client_secret/expires_at`，`client_secret` 就是直接Bearer凭证，`client_id`只是应用公开标识。`CredentialView` 永不包含秘密或摘要；目录保留凭据总数，详情最多25条且有效凭证优先；历史分页最大limit100、offset10000。

`ApplicationCredential.legacy_expires_at` 保存切换前到期历史，当前 `expires_at` 可空。主流程迁移先禁用原已到期凭证及对应ApiKey，再把当前截止置空；旧禁用、撤销和历史截止不会被清除或恢复。鉴权不把历史截止当作新的到期规则，但始终检查当前enabled/revoked及ApiKey状态。管理员重新启用应用不会恢复已禁用或撤销的凭证。

签发使用单次operation_id，重复返回冲突而不再次交付秘密；提交结果未知时只查元数据核验，不能自动重签或重发写操作。秘密响应no-store，不放URL、日志或前端持久存储。

## 新结果模式与历史上限

新接受在 `RunAccessContext.fixed_projection` 固定 `{version:2,mode:"business_result"}`，只能由服务端产生。新模式仅读取 `Run.result` 业务JSON；不会加载或返回 `Run.inputs`、`Run.trace`、bundle及原始证据。响应保留本次请求trace_id供关联错误，不是运行trace正文。POST与列表不加载result。

业务结果须为JSON对象，最多32层、100000个节点，字节上限使用接受/当前内部预算的较小者；非法类型、NaN、损坏模式或超限均失败关闭，不截断成成功，也不降级为内部原文。

旧运行的 `leaves` 投影不会升级成v2。其列表/详情仍要求当前历史读取scope及具体Grant有效；读取按旧固定路径与当前历史Grant路径交集重建。新增当前字段不扩大旧接受上限，旧接受空字段仍是空对象；旧当前授权已取消时不可见，不能因新直接凭据透传完整历史结果。旧执行运行同样继续检查其接受scope与当前历史执行Grant。新运行不受已退出的scope/Grant配置影响。

## 幂等、预算和副作用

幂等继续使用租户、应用独占service、运行类型、场景、request_id。相同正文只接受一个run，不同正文409；换凭证不改变应用身份或重复执行。固定版本和deadline不因重取、凭据禁用或普通重试延长。

平台保留全入口/租户/应用数据库持久令牌桶，以及持久运行计数的接受并发。新应用只建立api桶；历史token桶保留但新协议不使用。默认应用120次/分钟、突发20、并发10、请求1MiB、业务结果256KiB、deadline120秒；入口及租户的共享限制仍由 `ApplicationLimits` 控制。用户没有预算修改接口；数据库不可用或预算不可确认时失败关闭。

禁用凭证立即拒绝后续请求；已受理运行保留其接受事实，正常凭据禁用不自动取消。应用停用、service能力撤销或策略删除会阻止领取或下一次外部发送。已发副作用不宣称回滚，继续遵守原attempt/fencing/结果未知契约；检查后已在途发送仍存在明确时间边界。

## 审计、错误与验证

审计沿用 `security.application.created/updated/credential_issued/credential_revoked/evaluation_accepted`。直接凭据认证成功使用 `security.application.credential_used`，每凭证每分钟至多一条并维护最近使用；拒绝使用 `security.application.credential_rejected`，匿名事件不伪造管理员，不保存秘密、摘要或底层异常。历史 `token_issued/token_rejected` 动作事实保留，不再生成新的OAuth换票事件。

401为凭据或当前主体无效，403为管理权限或执行能力不足，跨应用/租户与不可见策略统一404。输入422、正文413、读取超时408、CAS/幂等409、速率/并发429（Retry-After）、依赖/投影不可确认503。所有开放响应禁缓存，业务错误不回显输入或内部异常。

测试见 `tests/unit/test_application_security_contracts.py` 与 `tests/integration/test_application_open_api.py`。真实集成必须显式注入隔离QA配置及 `AGENT_PLATFORM_TEST_MYSQL_PORT=25416`；不会回退日常 `.env`，不使用SQLite证明锁语义。覆盖直接凭据用途、禁用、同应用幂等、跨应用/租户、真实发布/Worker、历史字段上限、双Engine预算/回滚、流式限长、凭据分页及真实HTTP池等待撤权后的零发送与资源释放。


## Workflow触发器复用

HTTP与入站WebSocket实例复用本模块的长期凭据和ApplicationEvaluationService，不签发新的令牌体系。接受事务通过EvaluationAcceptanceGate在应用锁之后复核触发器并写入运行归属；不影响原直接/policies/{id}/evaluations接口。WS逐帧重新认证和扣除相同的持久预算，运行结果仍使用原应用投影。说明见../workflow_triggers/README.md。

### 限流与并发核验

在 API 进程复用 Broker 地址及 Valkey 同槽前缀，Redis Lua 使用服务端时间，按入口、认证后的租户及应用两个阶段原子检查扣减，过载直接拒绝。连接数和单次超时由 `AGENT_PLATFORM_BUDGET_CONNECTIONS` 与 `AGENT_PLATFORM_BUDGET_TIMEOUT_SECONDS` 控制，默认 16 和 0.2 秒。连接失败、脚本超时或丢键时不能重获第二份突发额度，因此放行仍需扣除同一组 MySQL 持久额度。入口和租户大桶等分 10 片，Lua 从同一键返回轮转片号，异常时随机选片。常态按主键顺序只锁对应入口或租户的一片和必要的应用原桶，缺桶才幂等初始化并重读。若一片不足，释放锁后重开短事务，按序锁定该阶段的完整分片和相关应用桶，再按数据库时间重新计算。优先从最满的一片扣，不足时按 DECIMAL 持久精度合并零头。某个维度不足时整组持久扣减均不生效。极端偏斜或降级且接近限额时会增加锁与读取，避免分片仍有额度却持续拒绝。脚本响应丢失或后续失败可能保守消耗令牌，受理回滚不会占用运行并发。切换部署时先停旧入口并排空，等待至少一个补充周期（60 秒）后再启新入口，禁止新旧桶同时受理。

同应用的受理仍锁定应用与凭据复验。在冻结目标和写入运行及审计后，使用独立互斥行串行化提交前的单次条件聚合，超限则全部回滚。要求 READ COMMITTED。单测见 `tests/unit/test_backend_admission.py`。
