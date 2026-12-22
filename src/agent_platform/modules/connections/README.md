# 登记连接与凭据

`ConnectionService` 负责租户内连接登记、不可变 ConnectionRevision、加密秘密与公开快照。`bootstrap/runtime.py` 通过 `DatabaseCredentialResolver` 把此服务适配到 PoolRegistry；每次借用前检查租户、enabled、固定快照和当前凭据代次。Connector/PoolRegistry 负责真实数据 I/O，本模块不把凭据交给前端、模型、bundle 或 Git。

连接创建输入将 `config` 与 `credential` 分离。config 通过引擎 ConnectionConfig/ConnectionSnapshot 校验；凭据使用部署者提供的 Fernet 密钥加密落库。详情仅返回 has_credential、credential_generation 和非秘密配置。更改配置创建新 revision，旧运行仍引用原 revision；secret_ref 固定连接 ID，凭据 generation 可独立轮换。生产必须备份加密密钥并限制环境与数据库权限，丢失密钥无法解密。

Doris连接统一使用`kind=doris`，`config.doris_version`可声明数值`2`或`4`，仅适用于Doris；修改版本创建新修订。字段进入公开目录、固定快照及Agent数据库资源目录，旧连接缺值保持“版本未声明”，序列化省略该字段，不能补成4或添加null改变历史摘要/回执。`database.execute`仍只有一个入口，沿固定连接ID/修订取得主版本，模型输入和绑定不增加第二份版本选择；旧`doris.*`工具保留原只读协议。

SQL Server 使用 `kind=sqlserver`，复用 `host`、`port`、`database`、TLS、超时和连接池预算字段。运行时通过 SQLAlchemy `mssql+aioodbc` 使用微软 ODBC Driver 18，凭据仍由服务端解析并按租户、连接修订、凭据代次和用途隔离。该连接类型仅提供受 sqlglot `tsql` 方言和参数绑定保护的只读取数，不能绑定 `database.execute` 账号执行工具；`SELECT TOP` 由 AST 预算改写，未使用字符串拼接或用户参数插值。TLS 开启时要求 ODBC 驱动校验证书，`ca_file` 不会被拼进连接字符串，宿主必须把 CA 加入系统证书库。

显式主版本在每个新物理连接交付前，通过普通账号可读的`SELECT @@version_comment`核对实际Doris构建；`VERSION()`返回的MySQL兼容版本不用于此判断。不需要`SHOW FRONTENDS/BACKENDS`管理权限，不改写源SQL或复制源端权限。版本不符返回`DORIS_VERSION_MISMATCH`，无法识别返回`DORIS_VERSION_UNVERIFIED`；此时用户SQL尚未发送，账号执行保存确定拒绝回执。旧未声明连接保持原路径，不新增版本读取或回填运行证据。

`validate_snapshot` 将候选快照与服务端登记版本规范化后精确比较，禁止伪造 host、secret_ref 或预算。连接测试用短生命周期有界测试池，SQL 探针通过 SQLAlchemy `select(literal(1))`，HTTP 使用本次受测配置地址；错误只返回脱敏机器码。

登记前可调用`POST /admin/riskcenter/connections/test`，传`{kind, config, credential}`，无需名称。`ConnectionInspectionService.probe_draft`要求管理权限，入口释放认证读取事务后复用同一探针，返回`{status:"PASSED", elapsed_ms}`；失败使用原脱敏错误契约。此动作不保存连接、凭据或修订。`tests/unit/test_connection_draft_probe.py`覆盖输入、权限及探测契约。

管理 API 提供创建、详情、revision、test、rotate-credential 和启停。分页列表使用一次 ORM join 避免 N+1。停用先提交数据库，再通知本进程池排空；其他进程下一次借用同样由 resolver 拒绝。

旧 Agent Doris 工具的查询/资源权限/证据由独立 DataQueryService 负责，保留旧只读取数协议。新账号执行走下文 SqlExecutionService，源端账号决定权限。不能把 MySQL 协议测试当作实际 Doris 验收。

## 数据库账号执行

`SqlExecutionService(database, authorizer, connectors).execute(SqlExecutionCommand(...), DatabaseToolContext(...))`
执行固定 SQL/MySQL 或 Doris 连接的一条原文 SQL。新绑定必须明确指定
`binding_protocol_version=1/access_mode=database_account`，只包含连接、固定修订与返回预算。
`DatabaseAccountAuthorizer` 校验实时身份、租户、连接停用和固定修订；表列、函数、DQL/DML/DDL
及跨库权限由实际账号决定，不读取旧 DorisGrant。无默认库时 database 可以为空。

例如内部用例构造 `SqlExecutionCommand(connection_id=connection_id,
sql="INSERT INTO events(id) VALUES(:id)", parameters={"id": 1})`，可信 context 从运行注入，
不能由模型填写。值参数精确匹配占位符；每次独立提交，不支持跨调用事务。

`adapters/connectors/execution.py` 使用现有 PoolRegistry、秘密代次与额度；流式返回有界行/字节，
不改写 SQL 或给写命令加 LIMIT。新 MySQL 执行租约 AUTOCOMMIT，单条语句自提交，
无结果集命令仍确认后置 commit；首集 EOF 后显式 nextset 确认整个协议结束才报告 completed。
只返回首个结果集，不消费后续集；确定还有后续集或达到预算时，立即丢弃物理连接并
报告 accepted/truncated，不为提交排空未读尾部，也不保证源端已经取消或回滚。Doris AUTOCOMMIT，
ALTER/BUILD/SUBMIT 保守报告 accepted，查询作业状态需另一次独立执行。
驱动 returns_rows 区分表格/命令，空表格仍是 rows；rowcount=-1 映射为空和 unknown，
MySQL UPDATE 使用 FOUND_ROWS 所以标记 matched。公开源端 query/job ID 无可靠值时留空。
首集之后才返回的源端错误为 OUTCOME_UNKNOWN，保留数值源错误码，不报告首集成功或完整命令完成。
实现使用 SQLAlchemy 方言编译和安全参数绑定，再由锁版 asyncmy SSCursor 读取；避免
CursorResult EOF 的隐式 safeClose 吞掉后续错误或把原始错误写入日志。游标不执行
close/context-manager 排空，资源统一由该次物理连接失效释放。truncated 既可能表示首集被预算
裁剪，也可能表示后续结果集未读；accepted 不能用于推断过程的所有语句都已完成。
每次执行后仅丢弃该物理连接，USE、SET、临时对象不泄漏给后续租约。锁版 asyncmy 的
MULTI_STATEMENTS 在握手前清除，合法复合 DDL 不通过分号切割或 AST 白名单判断。

`execution_receipts.py` 在短 ORM 事务中锁定 Run、检查 attempt/租约并预留 PENDING；
唯一(tenant_id,run_id,tool_call_id)防并发发送。未决副作用指纹进一步阻断同一 Run 中
换调用 ID 或改变返回预算后重发相同 SQL/参数；完成后的新调用仍独立执行，不宣称防止
任意语义改写或 exactly-once。仅记录指纹、连接修订和结果事实，不存 SQL/参数或凭据正文。

凭据解析、连接池等待、驱动和游标准备均发生在业务 SQL 派发前。此阶段超时或拒绝保存 REJECTED 回执并返回具体错误码（例如 POOL_TIMEOUT）；取消会保存 DATABASE_CANCELLED_BEFORE_DISPATCH 并继续传播取消。同一调用 ID 复用原回执，确认未发送后可发起新调用。

源端权限拒绝为 DATABASE_SOURCE_PERMISSION_DENIED，确定语法/对象拒绝为
DATABASE_SOURCE_REJECTED。此分类只适用于命令的直接应答。存储过程可能在发回首个错误包之前已经提交写入，因此 CALL 的源端错误及成功之后连接清理失败均保存未知回执。发送后断线、超时、取消、commit 确认或回执保存失败为
DATABASE_OUTCOME_UNKNOWN；先核验 execution_id/源端，禁止自动重发。取消不证明回滚。
原发送 token 可以在运行取消后补充执行观察，但不能复活 Run 或向失效模型投递成功。
恢复遇到未完成回执同样报告未知；平台 ORM 与外部提交不在同一原子事务。

`execution_schemas.py` 维护具名请求与结果，`execution_models.py` 维护独立回执 ORM，
回执模型纳入当前统一 ORM 和完整建表 SQL。验证入口为
`test_database_execution.py`、`test_database_account_execution.py`、
`test_database_execution_receipts.py`；集成 fixture 创建并清理随机独立平台/源端库，
不会迁移共享预览库或对现有业务对象执行 DDL。

`DatabaseExecutionReceiptReader` 提供只读核验，`GET /admin/riskcenter/database-executions?run_id=...&offset=0&limit=30`
返回私人运行的有界摘要页（最多100项，不选择或反序列化完整结果 JSON），
`GET /admin/riskcenter/database-executions/{execution_id}` 按需读取详情。二者均要求 READ+EXECUTE 和
tenant/actor 私人归属，不需要 DATA_READ；越权与不存在统一404。PENDING 的
completion_state 为 unknown，并保留未确认事实。连接停用或运行终态后仍可核验已有私人回执，
查询不解析凭据、不回源、更不重新发送 SQL。

验证入口为 `tests/integration/test_core.py`（凭据加密、快照伪造、租户隔离、真实 SQL 与离线回放）以及 `tests/integration/test_sql_connector.py`（驱动、参数与类型）。

## 完整连接参数与资源门禁

ConnectionConfig 的 `pool_pre_ping` 控制 SQLAlchemy 借用前健康检测；MySQL/Doris 的 `read_timeout_seconds` 传入锁版 asyncmy 驱动，SQL Server 的连接超时传给 aioodbc，查询操作和运行总 deadline 仍同时生效。HTTP 的 `http_max_connections`、`http_max_keepalive_connections`、`keepalive_expiry_seconds`、`write_timeout_seconds` 分别传给 HTTPX Limits/Timeout。HTTP 独立容量留空时兼容原 pool_size/max_overflow；写入超时留空继承读取预算。

SQL Server 依赖 `aioodbc`、`pyodbc`、unixODBC 和 Microsoft ODBC Driver 18。当前开发机未提供可用的 SQL Server 实例，因此只执行了离线配置、AST、池装配和探针替身测试，真实 SQL Server 参数/权限/故障矩阵仍需在安装驱动并配置隔离实例后验收。

`source_max_connections` 是每进程同租户、同连接 ID 的总连接额度，所有修订、凭据代次和用途一起计数，且还要满足部署 `AGENT_PLATFORM_POOL_WORKLOAD_CONNECTIONS` 各用途额度。`source_max_concurrency` 由单独 SourceGate 控制请求，并非驱动池大小的别名。多个驻留修订并存时保守取最小来源上限；预算压力下无租约的旧修订池可以回收，之后仍按原固定配置重建。多进程部署需按实例数拆分源端总额，本实现不声称跨机器全局信号量。

注册表在同一事件循环内预留池容量，同一池的并发借用共享一次建连。已命中的池不会因为池数量到达上限而被淘汰。需要新建池时才按容量回收空闲项，建连和关闭只让等待相应资源的任务等待。尚在创建或关闭的资源均计入预算，撤换期间完成的建连不会交付给调用方。

## 轮换兼容、排空与软删除

`rotate-credential` 可传 `compatible_revisions`，默认只含当前修订；一次最多100个修订，所有真实探测合计最多20秒（小于管理台30秒请求预算）。提交时再次锁定并校验 active_revision/generation。响应 `credential_revisions` 明确给出成功验证的范围，NULL 仅表示旧系统未记录逐修订探测，不表示历史已验证。带新凭据的配置修订默认仅验证新修订；不兼容的历史配置发起新租约会收到 `CREDENTIAL_REVISION_UNVERIFIED`，不得回退旧秘密。

PoolRegistry 观察新代次后标记同来源所有旧代次池排空；仍在使用的旧容量不提前释放。`drain_timeout_seconds` 到期只取消该池追踪的租约持有任务，由 SQL invalidate / HTTP 流关闭释放实际协议资源；排空前已持有 I/O 可以正常完成，Run fencing 不变。资源关闭本身也有期限，关闭超时保留 draining 条目及预算，不谎报释放。当前进程显式停用/软删立即标记排空，其他进程通过下一次权威 resolver 检查发现撤权；没有声称具有即时跨进程广播。

新增 `GET /connections/{id}/revisions` 有界公开历史；`DELETE /connections/{id}` 请求 `expected_revision/reason` 只写 deleted_at 和 enabled=false，不物理删除历史修订。默认列表隐藏软删，可 `include_deleted=true` 查阅。软删不可重新启用、修订、轮换或新借用；仍可审计历史。停用/启用/删除均由应用服务记录审计。

迁移 `e6c94a0bd173` 增加 deleted_at 和 credential_revisions，串接 d871b6c320f9。管理台 `features/connections/` 分拆 ConfigForm/CreateForm/Editor/History/CredentialFields，配置和秘密单向分离；轮换兼容范围通过历史版本勾选。启停使用受控Toggle，软删除和轮换使用站内任务/确认；提交成功后刷新失败仅重读，不重复写入。

## 新增验证与边界

- `tests/unit/test_connection_limits.py`：实际工厂参数、跨修订/用途并发、来源与用途双预算、旧池有界取消、闲置历史池重建、SQL 驱动码分类。
- `tests/integration/test_connection_lifecycle.py`：真实 localhost MySQL ORM 与临时 HTTP 探针、轮换兼容/失败保持、启停、CAS、软删历史及租户隔离。
- `tests/integration/test_connection_driver_faults.py`：只读合成 SELECT 通过测试专属 TCP 代理延迟或断开自己的连接，真实 asyncmy 超时/断线/取消后新查询恢复，不停止数据库或干扰其他连接。
- `web/src/features/connections/Connections.test.tsx`：完整字段、只读、取消零写入、删除原因、明确兼容范围以及刷新失败不重复轮换。

这些本地 MySQL 证据不替代真实 Doris 故障矩阵、生产授权或集群容量验收。当前契约包新增默认字段时通过compile_snapshot保留原始身份及固定证据key；旧格式只保留历史读取，test_legacy_bundle_execution验证其新执行被拒绝。不能通过重写历史摘要使旧来源证据冒充当前契约。

## Agent发现、连通测试与回执核验

`connections.list/get/test`分别发现有界公开目录、读取当前或固定修订、执行显式修订的连通测试。`ConnectionDirectoryReader`在ORM分页/count前按可信`connection_ids`过滤，只投影公开字段及“是否配置凭据”，不读取密文正文或解密。省略get修订读取当前；明确修订不存在返回`CONNECTION_REVISION_NOT_FOUND`，不会回退latest。连接发现不授予SQL执行，后者仍需独立`database_connections`固定账号绑定。

`ConnectionInspectionService.prepare/probe/verify`供HTTP及Agent共同使用：准备阶段检查`connections.manage`、租户、实时启停和凭据兼容，释放业务事务后真实探测，最后重新检查同修订及凭据代次。`PreparedConnectionInspection`仅服务端内部持有，禁止序列化或记录。总预算覆盖创建、实际探测和关闭，并为有界清理预留预算；Agent另受父run及已建立活动预算deadline限制。取消原样传播，超时/关闭失败不返回PASSED。探测只说明该次连通性，不代表业务查询或源端写入成功。

Agent测试先保存PENDING工具回执再释放事务。同call仍PENDING返回`CONNECTION_TEST_PENDING`，不重复网络观察；成功回执保存固定连接修订、观察到的凭据代次和UTC时间。撤权/父fence失效后不能提交成功；旧成功重读仍验证当前授权与连接实时可用。新工具摘要包含原参数与可信有效资源交集，调用方传宽配置不能扩权，收紧配置不能借旧目录/回执返回旧范围信息。

`database.receipts.list/get`仅核验当前Agent父run自己的执行事实，模型不能填写run_id/身份。`ExecutionReceiptReadScope`独立注入当前run及固定`(connection_id,revision)`集合，Reader在ORM查询内同时过滤tenant/actor，列表不加载结果正文。READ+EXECUTE沿用账号协议，不增加DorisGrant或DATA_READ限制。连接停用仍可核验已存事实；UNKNOWN/PENDING/ACCEPTED原样保留，工具不回源、不读取凭据、不触发SQL重发。

使用形状（仅示意，claim/config/call_id由可信运行工厂注入）：

```python
result = await gateway.run(
    "connections.test",
    {"connection_id": connection_id, "revision": 1},
    call_id,
    claim,
    config,
)
```

验证入口：`test_connection_discovery_tools`覆盖严格schema、创建/关闭总预算和取消；`test_agent_connection_discovery`使用真实MySQL及本机HTTP验证范围先于分页、同call/并行事务、撤权/代次复核和当前run私人回执。该回执投影用例通过ORM登记受控观察事实，不宣称执行了源端SQL；实际执行故障仍由原`test_database_execution_receipts`覆盖。

## 数字关联与公开快照

`Connection.id`和修订行键为内部自增键；修订、授权和执行回执的关联使用内部数字键。管理入口先按可信租户及`Connection.uid`解析一次资源。`ConnectionSnapshot.id/secret_ref`、授权绑定、工具回执和公开目录仍使用UUID；批量快照联表解析，不能逐行读取秘密。执行回执的独立`uid`用于公开核验；源端命令结果和未知防重语义保持不变。
