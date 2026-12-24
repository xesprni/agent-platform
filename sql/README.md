# 应用库启动迁移与双引擎部署

API、Worker 父进程、Beat、Kafka Ingress、结果投递和独立 MCP 在就绪前调用 `Database.prepare()`。首次部署只需提供一个已创建的应用数据库。业务表、结果表、配置历史和 Agent 状态均保存在此库。新版本默认自动建表、升级、回填和检查 SDK。管理员仍通过首次设置或显式初始化创建。

## 选择目标

以下为部署模板。请通过受控配置注入地址和密钥，账号密码中的特殊字符按 URL 百分号编码。每次部署只选一组，同一集群所有角色使用相同引擎和库。

```dotenv
AGENT_PLATFORM_DATABASE_ENGINE=mysql
AGENT_PLATFORM_DATABASE_URL=mysql+asyncmy://USER:PASSWORD@mysql:3306/agent_platform
AGENT_PLATFORM_DATABASE_AUTO_MIGRATE=true
AGENT_PLATFORM_DATABASE_MIGRATION_LOCK_SECONDS=120
```

MySQL 为默认引擎，原有地址可直接沿用。支持 MySQL 8.0.19+ 或 8.4，建库使用 InnoDB、utf8mb4 和 utf8mb4_bin。驱动固定为 asyncmy。

```dotenv
AGENT_PLATFORM_DATABASE_ENGINE=sqlserver
AGENT_PLATFORM_DATABASE_URL=mssql+aioodbc://USER:PASSWORD@sqlserver:1433/agent_platform
AGENT_PLATFORM_DATABASE_DRIVER=ODBC Driver 18 for SQL Server
```

SQL Server 使用 2022、兼容级别 160、默认架构 dbo，建议建库时指定 Latin1_General_100_BIN2_UTF8 并开启 READ_COMMITTED_SNAPSHOT。Linux 需安装 unixODBC 与微软驱动，生产镜像已包含。默认加密并验证证书，可在 URL 中指定 HostNameInCertificate。仅本机自签测试可以追加 `?TrustServerCertificate=yes`。驱动配置与 URL 的 driver 参数须一致。引擎别名为 mssql。DATABASE_DSN（带 AGENT_PLATFORM_ 前缀）接受完整 SQLAlchemy URL，可替代 DATABASE_URL，若同时提供必须相同。使用系统 ODBC DSN 时可写 `mssql+aioodbc://USER:PASSWORD@/agent_platform?dsn=PlatformWriter`，DSN 在各主机预先注册，须指向同一数据库。

SQL Server 会话启用 QUOTED_IDENTIFIER、ANSI_NULLS 和 LongAsMax。库名、DSN 名和证书主机名拒绝分隔符 `;`、`{`、`}`、`=`。密码会保留两端空格并按 ODBC 规则转义，切勿将密码写入 URL 的查询参数。主池单条语句默认 180 秒，状态池为 30 秒，状态池每进程每循环最多 4 条连接，由 AGENT_PLATFORM_DATABASE_STATEMENT_TIMEOUT_SECONDS、AGENT_PLATFORM_STATE_STATEMENT_TIMEOUT_SECONDS、AGENT_PLATFORM_STATE_POOL_SIZE 控制。schema 和 perf_backfill 入口沿用主池语句预算。启动迁移和 SDK 初始化按 AGENT_PLATFORM_DATABASE_MIGRATION_STATEMENT_TIMEOUT_SECONDS 单独配置，默认每条 600 秒。获取应用锁时按需将 ODBC 预算提高至等待秒数向上取整再加 5 秒，随后恢复，归池不改变运行时预算。SDK 整次初始化仍受 AGENT_PLATFORM_SDK_SCHEMA_INITIALIZE_TIMEOUT_SECONDS 限制，默认 120 秒。锁忙返回 SDK_INITIALIZATION_BUSY（409），锁断开或总预算耗尽返回 SDK_INITIALIZATION_FAILED（503），结构不一致返回 SDK_SCHEMA_INCONSISTENT（409）。查询超时不代表提交一定失败，不要重放含外部副作用的操作。

本机可在导出 MSSQL_SA_PASSWORD 后运行以下命令。样例固定 SQL Server 2022 CU28 GDR1，仅绑定本机端口，SQL Server 为 11433，Redis 为 16379。等待 create-database 成功退出后连接 agent_platform。生产使用独立低权限账号，切换 URL 不会跨引擎复制数据或转换已有 SDK 快照。

```sh
docker compose -f deploy/compose.sqlserver.yml up -d
docker compose -f deploy/compose.sqlserver.yml ps -a
```

## 升级和恢复

升级旧库前先备份并停止旧版本写入。迁移锁只协调新版本启动者。受理限流切换要求另见[应用说明](../src/agent_platform/modules/applications/README.md)。部署者需要建表、改表、建索引、读取目录和业务读写权限。SQL Server 还要能够获取应用锁。多副本可同时启动，按数据量预留首次回填、启动探针和争锁预算。

1. 读取表清单和 schema_migration 连续回执。每条记录含版本、名称、引擎、SHA-256 校验和与数据库 UTC 执行时间。最新库只读跳过，不取迁移锁。需要全面核对列和索引时执行下文的 check。
2. 未完成时独占物理连接并取会话锁。MySQL 使用按库隔离的 GET_LOCK，SQL Server 使用数据库范围的 sp_getapplock。锁内重读版本，跨事务保留会话，检查 RELEASE_LOCK 或 sp_releaseapplock 结果。异常时回滚未提交部分，销毁异常连接。争锁超时或权限不足会阻止服务启动。
3. 全新空库按 ORM 一次创建最新的 76 张业务表及索引、版本表和 SDK 组件，成功后在一个事务记入全部回执，无需扫描历史数据。历史库按目录补齐缺失项目，逐条检测下表的增量。只替换已知两列旧版 ix_run_tenant_created。同名异构索引、未知表、视图和不兼容结构均会阻止启动。
4. 存量库以主键游标分批重算派生列，每批 500 行，仅更新结果不同的行，保留原文。profile_id 与 destination_id 只接受 JSON 字符串，损坏的绑定保留拒绝标记，schema_version 限定在有符号 32 位整数范围内。MySQL DDL 隐式提交，步骤中断后重新启动会探测已完成部分，回填可重跑。SDK 步骤继续检查其自有迁移记录。MySQL SDK 内部 DDL 和版本记录不一致时保留现场，先由 DBA 核验恢复，禁止伪造版本或直接删表。
5. 校验和冲突或数据库版本超前时检查镜像和数据库是否匹配，不更新历史回执。数据库及 SDK 需整体备份和恢复。长时间迁移可先用 DBA 运行一次显式初始化，业务进程设置 `AGENT_PLATFORM_DATABASE_AUTO_MIGRATE=false`，启动只读校验。该开关不禁止管理员明确调用的初始化入口。

```sh
uv run python -m agent_platform.bootstrap.initialize
uv run python -m agent_platform.bootstrap.schema check --url-env AGENT_PLATFORM_DATABASE_URL
uv run python -m agent_platform.bootstrap.schema preflight --url-env AGENT_PLATFORM_DATABASE_URL
```

显式初始化与服务共用迁移策略，若同时配置 BOOTSTRAP_PASSWORD 还会创建部署管理员并安装内置 Skill。schema create 仍只支持单实例空库业务结构安装。无历史回执的 DBA 完整安装在关闭自动迁移时须已有全部业务和 SDK 表及正确回填。校验命令从进程环境读取明确地址。`check` 保持业务结构检查的兼容语义，`preflight` 额外核对已有回执和 SDK，包括 SQL Server 状态表的列与索引。两者均只读，不取得迁移锁。

### 既有低权限 MySQL 账号

仅有 SELECT、INSERT、UPDATE、DELETE 的账号无法首次创建迁移表。先停止旧写入者并备份，使用受控的同库迁移账号运行以上 initialize，随后执行 preflight。确认成功再切回旧账号，授予新表所需的读写权限和目录可见性，设置 `AGENT_PLATFORM_DATABASE_AUTO_MIGRATE=false` 后滚动启动。无需给日常运行账号永久授予 DDL 权限。每次发版仍先由迁移账号追平版本，失败时保留现场，不能只关闭迁移跳过缺失步骤。

组合镜像的 PID 1 在启动 Supervisor 前独占执行一次 prepare。各子进程及独立部署入口照常校验，已完成时只读快速路径。预迁移阶段还没有 HTTP 端口，Kubernetes 必须为 startupProbe 预留足够的争锁、DDL、回填和进程启动预算，或先用迁移 Job 完成初始化。进程存活且代数及 PID 生日正确时，STARTING 在 AGENT_PLATFORM_COMBINED_STARTUP_GRACE_SECONDS 内可通过 /health/live，默认 300 秒，超过后记为 STALE，/health/ready 要求各角色已激活或 Beat 正常待命。

## 交付清单与实现边界

| 步骤 | MySQL | SQL Server |
| --- | --- | --- |
| 版本表 | schema_migration.sql | sqlserver/schema_migration.sql |
| 空库业务结构及结果表 | schema.sql 与 manifest.json | sqlserver/schema.sql |
| P0 认领与并发索引 | upgrades/perf_p0.sql | sqlserver/upgrades/perf_p0.sql |
| P1 投递与运行投影、索引替换 | upgrades/perf_p1.sql | sqlserver/upgrades/perf_p1.sql |
| P2 候选版本及目录索引 | upgrades/perf_p2.sql | sqlserver/upgrades/perf_p2.sql |
| 历史投影 | bootstrap/backfill.py | 同一实现 |
| Agent 状态 | initialize_agent_persistence.sql 对应锁版官方 setup | sqlserver/initialize_agent_persistence.sql |
| v7 投影修正和状态索引 | revisions/v7/backfill.py.txt | 同一投影及 revisions/v7/state.sql |
| v8 [助手协作](../docs/a2a-bots.md) 的九张表和索引 | revisions/v8/mysql.sql | revisions/v8/sqlserver.sql |

最新安装文件和 migration_checksums.json 由 tools.schema_export 导出。revisions/v1-v6 固定原始 SQL、投影源码及旧清单，由 revisions/checksums.json 逐文件保护。导出及 --check 均校验冻结清单的固定摘要，禁止覆盖历史脚本。新修订须新增版本目录、步骤和回执摘要，再显式更新清单及程序中的清单摘要，保留历史字节及回执算法。最新全量 SQL 的变化不改变 v1 摘要。不要将全量脚本和历史增量串联导入。历史 SQL 通过受信任的 ORM 生成步骤逐项核对后再补做。原 v5 回执只代表当时的投影，v7 追平错误类型或越界值。没有旧回执的库按顺序升级，单次启动内合并重复的投影重算。

SQL Server v7 在会话锁内将 lg_write 聚集主键重排为 thread_id、namespace_hash、checkpoint_id、task_id、position。用原始命名空间的 UTF-8 字节计算 SHA-256，回填 lg_store.namespace_hash 后加非空约束与复合索引。主键重建、添加可空列、收紧非空约束、建立索引各自提交。迁移器重复执行中间回填段，每次只更新最多 500 条空摘要并提交，直到返回零。同一数据库会话跨提交持锁，结构复检通过后才写回执。中断时保留已完成步骤，重启只回填剩余空摘要。请通过 initialize 或启动迁移器执行，避免手工单次执行 GO 分段遗漏剩余批次。v7/legacy/state.sql 保存已发布的 v7 原始摘要材料，不执行。原脚本与分批脚本各自受清单保护，两种执行路径的目标结构及唯一合法回执一致。大表重建索引前需为事务日志和停写预留空间与时间。

wheel 和镜像携带当前与历史资源。停写并确认列齐全后可在明确目标上运行 `python -m agent_platform.bootstrap.perf_backfill`，仅重算投影，不改回执。源码树保留 `python -m tools.perf_backfill` 兼容入口。

SQL Server 持久化与业务池分开。lg_checkpoint 存有类型的完整图快照和父指针，lg_write 保存可恢复写入，lg_store 以命名空间和键隔离长期记忆。命名空间摘要只作索引并复核原值。平台精确查找按命名空间、更新时间和键摘要使用复合索引，时间和摘要同时倒序。通用前缀查询保留子空间，可能遍历更多行。命名空间枚举按数据库中编码后的值续页，再按解码后的元组排序。范围过滤允许整数与浮点数互比，布尔值不作为数值，等值比较仍区分类型。SDK 序列化通道类型，标准库 JSON 编解码元数据和记忆。Store 沿用项目过期清理，不提供向量检索或原生 TTL。SQL Server 的 JSON、长文本、时间、布尔、长二进制和自增键分别使用 NVARCHAR(MAX)、DATETIME2(6)、BIT、VARBINARY(MAX) 和 IDENTITY。可空唯一键使用过滤索引，引用检查继续由 ORM 会话负责。空库脚本显式启用 QUOTED_IDENTIFIER 等过滤索引必需的会话选项，维护连接也应保留这些选项。所有更新读用 XLOCK、ROWLOCK，显式共享读用 HOLDLOCK、ROWLOCK。父行删除和子行插入按父键互斥。普通非锁定读取使用读提交快照。跳过已锁任务使用 UPDLOCK、READPAST、READCOMMITTEDLOCK，兼容读提交快照且避免再指定同组 ROWLOCK。限流与受理门的缺失键由 UPDLOCK 和 HOLDLOCK 保护。

## 验证

```sh
uv run python -m tools.schema_export
uv run python -m tools.schema_export --check
uv run pytest tests/unit/test_database_dialects.py tests/unit/test_schema_export.py -q
```

真实迁移验证见 [test_startup_migrations.py](../tests/integration/test_startup_migrations.py)。只对回环地址、库名以 ap_migration_ 开头的全新隔离库使用，每个用例使用不同库。显式设置 AGENT_PLATFORM_MIGRATION_TEST_KIND 为 fresh 或 legacy。后者可预装 3fe119d 的 schema.sql，也可让测试构造部分升级。测试注入故障和损坏回执，须销毁对应临时库。运行时验证见 [test_sqlserver_state.py](../tests/integration/test_sqlserver_state.py) 和 [test_agent_persistence.py](../tests/integration/test_agent_persistence.py)。


旧回执升级测试见 [test_revision_upgrade.py](../tests/integration/test_revision_upgrade.py)。先在仅回环可达、库名为 ap_trial_ 前缀的独立空库上，用 0380a61 镜像运行 tests/integration/seed_revision_6.py，再在新镜像中执行升级测试。两个阶段均须将 AGENT_PLATFORM_ORIGINAL_REVISION_DATABASE 明确设为该库名。结束后销毁隔离库。
