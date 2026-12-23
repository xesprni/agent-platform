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

本机可在导出 MSSQL_SA_PASSWORD 后运行以下命令。样例仅绑定本机端口，SQL Server 为 11433，Redis 为 16379。等待 create-database 成功退出后连接 agent_platform。生产使用独立低权限账号，切换 URL 不会跨引擎复制数据或转换已有 SDK 快照。

```sh
docker compose -f deploy/compose.sqlserver.yml up -d
docker compose -f deploy/compose.sqlserver.yml ps -a
```

## 升级和恢复

升级旧库前先备份并停止旧版本写入。迁移锁只协调新版本启动者。受理限流切换要求另见[应用说明](../src/agent_platform/modules/applications/README.md)。部署者需要建表、改表、建索引、读取目录和业务读写权限。SQL Server 还要能够获取应用锁。多副本可同时启动，按数据量预留首次回填、启动探针和争锁预算。

1. 读取表清单和 schema_migration 连续回执。每条记录含版本、名称、引擎、SHA-256 校验和与数据库 UTC 执行时间。最新库只读跳过，不取迁移锁。需要全面核对列和索引时执行下文的 check。
2. 未完成时独占物理连接并取会话锁。MySQL 使用按库隔离的 GET_LOCK，SQL Server 使用数据库范围的 sp_getapplock。锁内重读版本，跨事务保留会话，检查 RELEASE_LOCK 或 sp_releaseapplock 结果。异常时回滚未提交部分，销毁异常连接。争锁超时或权限不足会阻止服务启动。
3. 空库按 ORM 创建 67 张业务表及索引。历史库按目录补齐缺失项目，逐条检测下表的增量。只替换已知两列旧版 ix_run_tenant_created。同名异构索引、未知表、视图和不兼容结构均会阻止启动。
4. 全量反射后以主键游标分批重算派生列，每批 500 行，保留原文。MySQL DDL 隐式提交，步骤中断后重新启动会探测已完成部分，回填可重跑。SDK 步骤继续检查其自有迁移记录。MySQL SDK 内部 DDL 和版本记录不一致时保留现场，先由 DBA 核验恢复，禁止伪造版本或直接删表。
5. 校验和冲突或数据库版本超前时检查镜像和数据库是否匹配，不更新历史回执。数据库及 SDK 需整体备份和恢复。长时间迁移可先用 DBA 运行一次显式初始化，业务进程设置 `AGENT_PLATFORM_DATABASE_AUTO_MIGRATE=false`，启动只读校验。该开关不禁止管理员明确调用的初始化入口。

```sh
uv run python -m agent_platform.bootstrap.initialize
uv run python -m agent_platform.bootstrap.schema check --url-env AGENT_PLATFORM_DATABASE_URL
```

显式初始化与服务共用迁移策略，若同时配置 BOOTSTRAP_PASSWORD 还会创建部署管理员并安装内置 Skill。schema create 仍只支持单实例空库业务结构安装。无历史回执的 DBA 完整安装在关闭自动迁移时须已有全部业务和 SDK 表及正确回填。校验命令从进程环境读取明确地址。

## 交付清单与实现边界

| 步骤 | MySQL | SQL Server |
| --- | --- | --- |
| 版本表 | schema_migration.sql | sqlserver/schema_migration.sql |
| 空库业务结构及结果表 | schema.sql 与 manifest.json | sqlserver/schema.sql |
| P0 认领与并发索引 | upgrades/perf_p0.sql | sqlserver/upgrades/perf_p0.sql |
| P1 投递与运行投影、索引替换 | upgrades/perf_p1.sql | sqlserver/upgrades/perf_p1.sql |
| P2 候选版本及目录索引 | upgrades/perf_p2.sql | sqlserver/upgrades/perf_p2.sql |
| 历史投影 | 共用 bootstrap/backfill.py | tools/perf_backfill.py 为同一实现的维护入口 |
| Agent 状态 | initialize_agent_persistence.sql 对应锁版官方 setup | sqlserver/initialize_agent_persistence.sql |

启动执行 ORM 对应的结构操作。单步增量与打包脚本逐字校验后按需执行。不要将空库全量脚本和历史增量串联导入。migration_checksums.json 和 tools/perf_backfill.py 随 wheel 和镜像交付。仅在停写后并已确认列齐全时，通过显式环境变量设置应用库并运行 python -m tools.perf_backfill 可单独重算投影。该命令也会取得迁移锁，不改写迁移版本。发版后保留已登记版本源文件及校验和，新增变化须附独立步骤并保留上一版摘要匹配。

SQL Server 持久化与业务池分开。lg_checkpoint 存有类型的完整图快照和父指针，lg_write 保存可恢复写入，lg_store 以命名空间和键隔离长期记忆。命名空间摘要只作索引并复核原值。SDK 序列化通道类型，标准库 JSON 编解码元数据和记忆。Store 沿用项目过期清理，不提供向量检索或原生 TTL。SQL Server 的 JSON、长文本、时间、布尔、长二进制和自增键分别使用 NVARCHAR(MAX)、DATETIME2(6)、BIT、VARBINARY(MAX) 和 IDENTITY。可空唯一键使用过滤索引，引用检查继续由 ORM 会话负责。空库脚本显式启用 QUOTED_IDENTIFIER 等过滤索引必需的会话选项，维护连接也应保留这些选项。普通更新读与共享读使用 UPDLOCK 或 HOLDLOCK 配 ROWLOCK。Kafka 订阅修改使用 XLOCK 阻塞共享读取，避免暂停事务写入触发器之前接收方仍能看到旧路由。跳过已锁任务使用 UPDLOCK、READPAST、READCOMMITTEDLOCK，兼容读提交快照且避免再指定同组 ROWLOCK。限流与受理门的缺失键由 UPDLOCK 和 HOLDLOCK 保护。

## 验证

```sh
uv run python -m tools.schema_export
uv run python -m tools.schema_export --check
uv run pytest tests/unit/test_database_dialects.py tests/unit/test_schema_export.py -q
```

真实迁移验证见 [test_startup_migrations.py](../tests/integration/test_startup_migrations.py)。只对回环地址、库名以 ap_migration_ 开头的全新隔离库使用，每个用例使用不同库。显式设置 AGENT_PLATFORM_MIGRATION_TEST_KIND 为 fresh 或 legacy。后者可预装 3fe119d 的 schema.sql，也可让测试构造部分升级。测试注入故障和损坏回执，须销毁对应临时库。运行时验证见 [test_sqlserver_state.py](../tests/integration/test_sqlserver_state.py) 和 [test_agent_persistence.py](../tests/integration/test_agent_persistence.py)。
