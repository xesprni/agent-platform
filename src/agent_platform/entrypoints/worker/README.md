# Worker 与控制循环

Celery 只传递 run_id 唤醒；MySQL 是运行、重试、租约和触发记录的唯一权威，Redis 不存业务结果。`ProcessWorker` 在 prefork 子进程内懒创建一个 asyncio.Runner、Database、Runtime 和 Agent 持久化连接；不跨进程或循环复用连接。正常退出排空 SDK 持久化和池；强制退出由租约恢复处理。

配置 `.env` 中的应用库、Redis、凭据解析及部署身份。Worker 父进程和 Beat 在接收任务或首次调度前完成[统一迁移](../../../../sql/README.md)，父进程预检池随后关闭。本地联调可手工启动一个混合池和 Beat：

```sh
uv run celery -A agent_platform.entrypoints.worker.celery_app:app worker --pool=prefork --concurrency=2 -Q rule,agent,control --loglevel=INFO
uv run celery -A agent_platform.entrypoints.worker.celery_app:app beat
```

生产可为 rule、agent、control 使用独立进程和并发预算。原生分片 Valkey 使用同一 Broker hash tag，三个队列及其确认事务共享一个槽；地址、TLS、重连和切换流程见[部署指南](../../../../docs/deployment-guide.md#生产-valkey-分片集群)。固定 Beat tick 扫描 MySQL，执行失效 lease 恢复、Agent 恢复待决标记、计划触发和未投递 run 补投。重复 tick 或重复消息仍由行锁、状态机和 attempt token 保护。Agent 过期运行进入 RECOVERY_PENDING 保留会话锁，不自动创建第二个写入者。规则运行恢复会创建新 attempt，旧 attempt 不能保存快照或最终结果。

## 组合容器与分布式调度

镜像默认通过 `apollo_start` 加载配置后运行 `container_start` 和前台 Supervisor。每个副本默认运行 API、三个独立 Worker、Beat、Kafka 接入和结果投递进程。只有启动器生成的当前代数可以报告本容器健康，心跳目录位于本地临时目录。API 读取本地记录，Worker 在消费循环中更新心跳，Beat 报告当前派发或待命状态。接入和投递在各自的事件循环中报告心跳，收到停止信号时先取消业务循环以释放连接。Supervisor 为退出的角色重新启动进程；如果启动重试耗尽，它会排空另外的角色并以非零状态退出。探针字段、Kubernetes 示例及拆分部署方式见[部署指南](../../../../docs/deployment-guide.md#53-启动基础应用)。

默认的 `DistributedBeatScheduler` 只发送项目已有的周期任务 `agent_platform.tick`。每个 Beat 使用进程唯一的标识向同一 Broker 竞争。脚本在队列所在 Redis 主节点上校验或续订租约、检查共享间隔并投递 Kombu 消息。暂停的旧主恢复后必须重新取得资格；健康待命的副本持续轮询。租约和间隔使用服务端 TTL，副本间无需共享文件。普通 Redis 以 Broker 数据库和实际队列前缀隔离；原生 Valkey 复用 Broker 的 hash tag 以便在同一槽内操作。账号需要在该队列及派生键上执行 `EVAL`、`GET`、`SET`、`EXISTS`、`LPUSH`。建议为 Broker 保留容量并采用 `noeviction`。

Broker 连接失败时，Beat 报告不可用并重新轮询。Redis 主从切换时，异步复制可能丢失最近的租约或通知，业务运行继续依赖 MySQL 的领取、幂等和恢复机制。新旧调度器混合发布时须先下线不参与选举的旧版 Beat。排查时分开查看本副本的 `/health/live`、`/health/ready` 和其中 `worker`、`beat`、`database`、`redis`、`schema`、`auth` 及已启用的 `kafka_ingress`、`result_delivery` 字段，再查 MySQL 运行是否已被领取。独立 API 不会因缺少本机 Worker 或 Beat 而失败，但仍会对 Redis 执行真实 PING。

控制进程还通过 SDK Store 主动清理过期 Agent 记忆；`AGENT_PLATFORM_WORKER_MEMORY_CLEANUP_SECONDS` 默认 60 秒，每页默认 100 条，单次默认 10 秒截止。游标仅在本进程保存，重启从头扫描；清理错误不会阻断运行补投，不删除对话 checkpoint。多控制进程可重复扫描，删除是幂等的。

任务使用 late ack、worker lost 重投、prefetch=1，无 Celery result backend。broker 发送失败保留已接受 run，后续扫描补投。`AGENT_PLATFORM_WORKER_TICK_SECONDS` 默认 5 秒；硬超时默认 90000 秒，visibility_timeout 默认 90060 秒且必须更大。业务 deadline 与 max_attempts 保存在 run，不能用 broker 的重试替代。Celery 5.6/macOS spawn 子进程显式初始化 SDK 的 tracing 缓存，Linux prefork 同样可用。

## 验证

单容器进程启停、消费者心跳及 Beat 选主的单元测试，可运行 `uv run pytest tests/unit/test_combined_container.py tests/unit/test_combined_runtime_health.py tests/unit/test_distributed_beat.py tests/unit/test_worker_process_proof.py -q`。
对独立的本机 Redis 与三主 Valkey 分别设置 `AGENT_PLATFORM_TEST_BEAT_REDIS_URL` 和 `AGENT_PLATFORM_TEST_VALKEY_CLUSTER_URL`，运行 `uv run pytest tests/integration/test_beat_broker_failover.py -q` 验证多候选竞争和标准 Worker 的消费确认。集成用例使用随机键前缀。镜像验收则应运行两个容器，分别检查其本地探针，关闭持有调度权的容器，并在剩余副本上验证已入队任务的实际完成。

先启动隔离的项目 MySQL/Redis 并执行迁移；`.env` 指向本地测试服务后执行：

```sh
uv run pytest tests/unit/test_schedule_clock.py -q
uv run pytest tests/integration/test_schedules.py -q
uv run ruff check src/agent_platform/modules/schedules src/agent_platform/entrypoints/worker tests/unit/test_schedule_clock.py tests/integration/test_schedules.py
uv run mypy src/agent_platform/modules/schedules src/agent_platform/entrypoints/worker
```

集成测试会创建独立队列和 Celery prefork 子进程，仅终止自身创建的进程组。强杀测试使用本地 HTTP 源阻塞一次真实取数，杀死测试 worker，等待短 lease 后重投，检查 attempt 历史及仅新 attempt 保存快照。共享 MySQL/Redis 不会被测试停止。测试中的显式 HTTP 故障源不等于真实 Doris 验证。

源连接池的预算环境变量、指标口径和日志采集方式见 [外部适配器说明](../../adapters/README.md#worker-指标与部署预算)。各子进程独立记录查询占用与等待；连接 API 不聚合 Worker。

### 队列隔离与快速唤醒

默认镜像在 Apollo 合并配置后为 control 补默认并发，分别启动 control、rule、agent。环境变量为 `AGENT_PLATFORM_WORKER_{CONTROL,RULE,AGENT}_CONCURRENCY`，默认分别为 1、2、2。独立变量优先，旧 `AGENT_PLATFORM_WORKER_CONCURRENCY` 只为 rule 和 agent 提供缺省值，旧值为 3 时总并发从 3 增至 7。请按全部子进程的连接上限调整资源。本机心跳分别核验，管理台聚合忙闲计数。

兼容旧的进程数量和队列契约，绕开镜像入口直接调用 `container_start` 且只显式传旧变量时仍启动混合池，并向标准错误输出告警。请显式设置 `AGENT_PLATFORM_WORKER_CONTROL_CONCURRENCY=1` 或使用镜像默认命令启用隔离。

Workflow 等待子运行审批时逐步退避至 15 秒。父运行有期限时沿用该截止时间，无期限时连续待审批达到 `AGENT_PLATFORM_WORKFLOW_APPROVAL_WAIT_SECONDS`（默认 3600 秒，范围 1–86400）后父节点抛出 `WORKFLOW_APPROVAL_TIMEOUT`。退出等待不会替子运行审批或取消审批。

API 与 Kafka 在事务提交后异步唤醒。失败、进程退出或满载时保留原派发意图，重复唤醒通过领取事务去重。控制轮询每类每轮最多 `AGENT_PLATFORM_WORKER_DISPATCH_MAX_BATCHES` 批（默认 10），每批最多 100，发送和即时任务的并发分别受进程级 `AGENT_PLATFORM_WORKER_DISPATCH_CONCURRENCY` 限制（默认 16）。

### SSE 唤醒

Worker 提交后向 Broker 频道 `ap:agent_run:{run_id}` 发布无正文提示。API 每条 SSE 流占用一个有上限的订阅连接，失联或满载时退回短查询。在每次输出敏感正文前及空闲保活时重新认证，每轮查询核验会话归属与 Profile。默认轮询间隔从 0.3 秒退避至 2 秒，保活与授权复验至多 15 秒。可通过 `AGENT_PLATFORM_AGENT_` 前缀的 `NOTIFY_CONNECTIONS`、`NOTIFY_TIMEOUT_SECONDS`、`POLL_MIN_SECONDS`、`POLL_MAX_SECONDS`、`STREAM_RECHECK_SECONDS` 配置。断开释放订阅，仅 MySQL 事件序号决定续传。
