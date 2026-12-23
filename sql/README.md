# 数据库建表与初始化 SQL

全新安装使用最新 SQLAlchemy ORM 或对应的完整建表 SQL。平台业务表、策略结果表和 Agent 持久化状态表统一使用同一个 MySQL 应用数据库。

## 文件说明

- `schema.sql`：全部 67 张项目表及其索引（含 `risk_policy_result`），无业务种子、无迁移版本表。
- `manifest.json`：记录唯一安装文件、项目表名、字节数及 SHA-256 摘要，用于离线一致性校验。
- `initialize_agent_persistence.sql`：对应锁定版本 `langgraph-checkpoint-mysql==3.0.0` 的 6 张 Agent 对话持久化表及初始版本数据，供无 DDL 权限的运行账号由 DBA 手动初装。

结构唯一来源为 `agent_platform.bootstrap.models.load_models()` 注册的 `Base.metadata`，可使用以下命令重新导出或只读检查一致性：

```sh
uv run python -m tools.schema_export
uv run python -m tools.schema_export --check
```

## 全新空库安装

先创建一个全新空库（MySQL 8.0.19+ 或 8.4），默认使用 InnoDB、`utf8mb4`、`utf8mb4_bin`。SQL 脚本本身不指定 `ENGINE` / `CHARSET` / `COLLATE` 或 `USE`。

以下两种建表方式择一执行（不可对已有非空库重复导入）：

```sh
# 方式一：通过 ORM 创建项目表
uv run python -m agent_platform.bootstrap.schema create --url-env AGENT_PLATFORM_DATABASE_URL

# 方式二：通过官方 MySQL 客户端导入完整建表 SQL
mysql --defaults-extra-file="$MYSQL_CLIENT_CONFIG" \
  --default-character-set=utf8mb4 --database="$DATABASE_NAME" < sql/schema.sql
```

随后校验结构并执行首次初始化（如使用网页首次设置，可跳过 `initialize`）：

```sh
uv run python -m agent_platform.bootstrap.schema check --url-env AGENT_PLATFORM_DATABASE_URL
uv run python -m agent_platform.bootstrap.initialize
```

## DBA 手动初装 Agent 对话存储

当应用账号不具备 DDL 权限时，由 DBA 在同一应用库确认 `checkpoints`、`checkpoint_blobs`、`checkpoint_writes`、`checkpoint_migrations`、`store`、`store_migrations` 六张表均不存在后，执行一次：

```sh
mysql --defaults-extra-file="$MYSQL_CLIENT_CONFIG" \
  --default-character-set=utf8mb4 --database="$DATABASE_NAME" < sql/initialize_agent_persistence.sql
```

执行后在管理台「系统管理 → 组件状态」点击「重新检查」，确认 Agent 对话存储处于就绪状态。

## 校验

```sh
uv run pytest tests/unit/test_schema_export.py tests/unit/test_database_identity.py -q
```

## 存量库升级

从 `3fe119d` 版本升级时，先停止写入并备份。选定应用库并按顺序执行 `upgrades/perf_p0.sql`，再执行下述其余增量。增量脚本只执行一次，不能与空库初始化重复执行。应用入口限流的切换等待要求见[应用说明](../src/agent_platform/modules/applications/README.md)。

P0 后依次执行 `upgrades/perf_p1.sql` 和 `upgrades/perf_p2.sql`。在所有进程仍停写时，显式设置应用库 `AGENT_PLATFORM_DATABASE_URL` 并执行 `uv run python -m tools.perf_backfill`。每 500 行独立提交，失败可修复后重跑。核对候选的格式版本、Run 的 Profile 引用、投递目标标识和最后尝试时间与原始快照、尝试表一致，再执行结构校验和启动。未回填前不开放查询。
