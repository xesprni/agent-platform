# 外部执行适配器

`connectors` 封装 SQLAlchemy/asyncmy 与 httpx；`pools` 管理进程和事件循环内的生命周期；`engines` 封装真实 ZEN。ORM 实体不进入这些接口。

## 装配与数据流

```python
pools = PoolRegistry(credentials=server_credential_resolver)
connectors = ConnectorRegistry({
    "sql": SQLConnector(pools),
    "doris": DorisConnector(pools),
    "http": HTTPConnector(pools),
})
runner = PolicyRunner(connectors)
# shutdown 中 await pools.close()；有租约的池会在归还后关闭。
```

`CredentialResolver.resolve(connection, context)` 必须验证租户与凭据引用，并仅返回已验证有效的凭据代际；注册表不保存明文日志。凭据轮换应先由连接管理服务测试新代际，再切换 resolver。新旧池共占预算，额度不足返回 `POOL_BUDGET_EXCEEDED`，不能临时超配。急撤权先拒绝 resolver，随后 drain。每个 Celery 子进程使用自己的稳定事件循环，不继承父进程池。

轮换时先回收同连接/版本/用途且已经无租约的旧凭据池，再计算新池预算，不等待旧池空闲 TTL。仍在占用的旧池继续计入额度，只有归还后才能释放；预算满额时不能为了新代际突破总连接上限。

查询通过 `QueryRequest` 指定参数、行数、字节和秒级超时。底层仅允许 SELECT 并拒绝写入、锁定和已知危险函数；Agent 的库/表/列、租户权限必须由 DataQueryService 额外校验。规则 SQL 是经版本审核固定的数据操作，不是平台持久化 SQL。返回 `ConnectorResult(value={rows,columns}, truncated, columns=(ColumnMetadata,...))`。SQLAlchemy 公共结果接口没有提供可靠数据库原始类型，`ColumnMetadata.type` 明确为 `unknown`，不会从第一行猜类型。Decimal 为精确字符串，日期/时间为 ISO；二进制和未知类型失败。

Doris 的 `list_tables` 与 `describe_table` 使用参数化 information_schema 查询，返回值仍需要上层按 Profile 的库表列范围过滤。当前已通过真实 MySQL 协议验证；实际 Doris 的方言初始化、取消与数据水位仍需要目标环境验证。

HTTP 仅访问登记 base_url 下的固定相对路径，不跟随重定向、不读取环境代理；GET 只绑定标量参数，声明只读的 POST 使用 JSON。响应先有界完整读取再解析，超限不返回半个 JSON。设置 source read-only 帐号仍是必要的部署约束。

## 错误和验证

错误以 `DomainError.code` 表达，不返回 SQL/凭据或驱动异常正文。超时取消尽力失效 SQL 连接，但不承诺源端计算立即停止。池 metrics 支持 tenant_id/connection_id 过滤；无过滤仅用于内部进程监控。

```sh
uv run pytest tests/unit/test_connectors_pools.py tests/unit/test_policy_execution.py
AGENT_PLATFORM_TEST_DATABASE_URL='<隔离MySQL连接>' uv run pytest tests/integration/test_sql_connector.py
```

真实测试不写业务表，验证参数绑定、Decimal/日期、有界流式结果、元数据和池复用；mock HTTP 用于验证 HTTP 请求契约与取消，不能作为业务 HTTP 或 Doris 连通性证据。

## Worker 指标与部署预算

`PoolOptions` 从 `.env`/环境读取 `AGENT_PLATFORM_POOL_` 前缀配置；也保留构造参数注入用于独立部署与测试。默认每进程最多 32 个池；workload 配额为 rule.online=40、agent.analysis=10、connection.test=5。配置示例见根目录 `env.example`：`AGENT_PLATFORM_POOL_WORKLOAD_CONNECTIONS` 是 JSON 对象，未列出的用途拒绝创建池；配置非法使装配失败，不能静默放宽额度。`AGENT_PLATFORM_POOL_IDLE_SECONDS` 默认 300 秒，池回收后不永久保存历史指标。

这些是**每进程保留容量上限**，并非集群预算：每个来源的 pool_size+max_overflow 累计受用途配额约束；同来源在 API/Worker 的每个进程均可有独立池，部署时需把源端可用连接数分配给全部进程数、全部用途及凭据轮换期间的活动旧池。平台 ORM 池与 Agent SDK 持久池另有自身配置，不计入外部源池预算。

Worker 通过 `ProcessWorker` 在子进程所属事件循环每隔 `AGENT_PLATFORM_POOL_METRICS_INTERVAL_SECONDS`（默认 30 秒）采集；租约结束也触发限频采集，关闭/回收某池时输出 final 快照。默认 `AGENT_PLATFORM_POOL_METRICS_ENABLED=true`，需要 INFO 日志级别。JSON 写入日志消息正文，普通 Celery formatter 保留数据，事件名为 `pool_metrics_snapshot`：

```sh
uv run celery -A agent_platform.entrypoints.worker.celery_app:app worker --pool=prefork --concurrency=2 -Q rule,agent,control --loglevel=INFO 2>&1 | tee worker.log
rg '"event":"pool_metrics_snapshot"' worker.log
```

每条快照包含 hostname/pid/进程实例 ID、池实例 ID、采集时间、tenant_id/connection_id/revision/workload、配置容量、驱动已借出/空闲连接数（SQLAlchemy 公共池接口，HTTP 无此接口时为 null）、租约、等待人数/累计等待秒数/池等待超时，以及 source_calls/source_active/source_seconds/source_max_seconds/source_errors/source_cancelled。不包含地址、SQL、参数、返回数据、错误正文、密码或 token。`source_seconds` 从取得池租约到归还计时，**含驱动 checkout/pre-ping、请求、读取、取消清理**，不应标成纯 SQL 执行时间。池队列等待单独记录；未进入租约的参数/授权错误不计源调用失败。

这是受限进程快照日志，不提供跨进程全量聚合或强一致计费。计数累计到单个池生命周期；日志系统应按 process.instance_id + pool_instance_id 取差值，不能把相邻累计快照直接求和。final=true 后该池不再占用容量。进程 SIGKILL 可能丢失最后采样区间，任务之间 Celery 的 asyncio 循环暂停也没有连续心跳；采集时间过旧应标为未知而非零。日志只进入有权限的运维系统，不把全部租户指标公开给业务用户。

连接 metrics API 保留 `scope=api_process_connection` 和 metrics 字段，并补充 collected_at、process、workers_included=false、当前租户/连接的 pool_snapshots。该 API 只代表处理本次请求的 API 进程，Worker 的真实观测来自上述进程日志；空数组不意味着 Worker 没有查询。
