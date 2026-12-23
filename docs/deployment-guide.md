# Agent Platform 部署指南

本文面向运维与平台部署人员，说明 Agent Platform 后端组合容器、前端静态控制台、MySQL 或 SQL Server、Redis（或 Valkey 分片集群）、可选 Kafka/MCP 及 Prometheus 监控的标准部署方式。

## 1. 运行拓扑与组件要求

| 组件 | 要求与说明 |
| --- | --- |
| **默认 MySQL** | MySQL 8.0.19+ 或 8.4（InnoDB、`utf8mb4`、`utf8mb4_bin`）。所有平台业务表、结果表与 Agent Checkpoint/Store 状态表共用同一应用库。 |
| **Redis / Valkey** | Redis 7+ 或原生分片 Valkey 集群，用作 Celery Broker 及可选名单缓存。若启用 Redis 结果投递目标，需配置独立实例且 `maxmemory-policy=noeviction`。 |
| **后端容器** | 基于根目录 `Dockerfile` 构建，默认通过 Supervisor 在单容器内运行 API（8080）、Celery Worker、Beat、受管理 Kafka 接入与结果投递，支持水平扩容。 |
| **前端控制台** | `pnpm --dir web build` 构建静态产物，配合 `deploy/nginx/default.conf.template` 反向代理至后端 API Service。 |
| **可选 SQL Server** | 2022、兼容级别 160、ODBC Driver 18、建议开启 READ_COMMITTED_SNAPSHOT。 |
| **可选外部数据源** | MySQL、PostgreSQL、Apache Doris 2/4、ClickHouse、StarRocks、SQL Server（ODBC Driver 18）、HTTP、Kafka、MCP。 |

## 2. 镜像构建与配置注入

### 构建镜像

```sh
docker build -t agent-platform:latest .
```

默认基础镜像为 `python:3.12.16-slim-bookworm`。构建时先按[微软 Debian 12 仓库公钥指纹](https://learn.microsoft.com/en-us/linux/packages#microsoftasc)校验下载的密钥，再由 APT 校验仓库签名，安装 `msodbcsql18=18.7.2.1-1` 并检查驱动注册。指纹变化或固定版本下架会中止构建。升级前应核对微软公告和 amd64、arm64 两个仓库索引，更新 `Dockerfile` 并在目标架构重新构建。

镜像默认 `APOLLO_ENABLED=false`，直接读取进程环境变量（推荐通过 Kubernetes Secret / ConfigMap 注入）。如需对接自建 Apollo 配置中心，在容器环境中设置：

- `APOLLO_ENABLED=true`
- `APOLLO_CONFIGSERVICE=http://<your-apollo-configservice>:8080`
- `APOLLO_APP_ID=<your-app-id>`
- `APOLLO_CLUSTER=default`
- `APOLLO_NAMESPACES=bootstrap`
- `APOLLO_ACCESS_KEY_SECRET`（如开启访问签名）

### 核心环境变量清单

完整示例参见根目录 [`env.example`](../env.example)。生产环境重点核对以下配置：

| 变量 | 说明 |
| --- | --- |
| `AGENT_PLATFORM_ENVIRONMENT` | `TEST`、`STAGING` 或 `PROD`，用于 MFA 验证器标签后缀。 |
| `AGENT_PLATFORM_DATABASE_ENGINE` | mysql（默认）或 sqlserver（别名 mssql）。 |
| `AGENT_PLATFORM_DATABASE_URL` | 选定引擎的完整 mysql+asyncmy 或 mssql+aioodbc 地址。也可设置 AGENT_PLATFORM_DATABASE_DSN，详见[双引擎示例](../sql/README.md)。 |
| `AGENT_PLATFORM_DATABASE_AUTO_MIGRATE` | 默认 true。DBA 已单独完成升级时可设置 false。 |
| `AGENT_PLATFORM_DATABASE_MIGRATION_LOCK_SECONDS` | 争锁超时，默认 120 秒，范围 0 到 3600。 |
| `AGENT_PLATFORM_DATABASE_STATEMENT_TIMEOUT_SECONDS` | SQL Server 主池、schema 和 perf_backfill 入口的 ODBC 单语句预算，默认 180 秒，范围 1 到 7200。 |
| `AGENT_PLATFORM_DATABASE_MIGRATION_STATEMENT_TIMEOUT_SECONDS` | 启动迁移和 SDK 初始化的单语句预算，默认 600 秒，范围 1 到 7200。SDK 初始化仍受总时限约束。 |
| `AGENT_PLATFORM_COMBINED_STARTUP_GRACE_SECONDS` | 组合容器中角色首次 STARTING 回执的存活宽限，默认 300 秒，范围 1 到 7200。 |
| `AGENT_PLATFORM_STATE_STATEMENT_TIMEOUT_SECONDS` | SQL Server 状态池单语句预算，默认 30 秒，范围 1 到 600。 |
| `AGENT_PLATFORM_STATE_POOL_SIZE` | 每个事件循环的 SQL Server 检查点与记忆共用连接数，默认 4，范围 1 到 32。 |
| `AGENT_PLATFORM_REDIS_URL` | Celery Broker 连接串；生产建议启用 TLS（`rediss://...`）。 |
| `AGENT_PLATFORM_SECRET_KEY` | 至少 32 字符随机密钥，用于 CSRF 签名等；同环境所有副本保持一致。 |
| `AGENT_PLATFORM_CREDENTIAL_KEY` | Fernet 密钥，用于加密保存外部连接与资产凭据，须长期持久化保存。 |
| `AGENT_PLATFORM_JWT_PRIVATE_KEY_B64` / `AGENT_PLATFORM_JWT_PRIVATE_KEY_FILE` | RS256 私钥（内联 Base64 或 0600 权限文件二选一）与 `AGENT_PLATFORM_JWT_KEY_ID`。 |
| `AGENT_PLATFORM_AUTH_COOKIE_SECURE` | 生产 HTTPS 必须设为 `true`。 |
| `AGENT_PLATFORM_AUTH_TRUSTED_ORIGINS` / `AGENT_PLATFORM_CORS_ORIGINS` | 明确填写管理台 HTTPS Origin 数组，禁止通配符。 |
| `AGENT_PLATFORM_TRUSTED_CA_DIR` | 外部连接自定义 `ca_file` 的受控根目录，留空则拒绝自定义 CA 路径。 |
| `AGENT_PLATFORM_OUTBOUND_HOST_ALLOWLIST` | 允许额外非公网出站地址的主机名/IP/CIDR JSON 数组。 |

生成密钥命令（在受控终端执行，不写入版本库）：

```sh
uv run python -c 'import secrets; print(secrets.token_urlsafe(48))'
uv run python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
uv run python -m agent_platform.entrypoints.signing_key_init \
  --private-file var/auth-keys/private.pem --public-file var/auth-keys/public.pem
```

### 生产 Valkey 分片集群（可选）

使用原生分片 Valkey 作为 Celery Broker 与名单缓存时，通过 Secret 注入 TLS 连接串并开启集群模式与固定 Hash Tag：

```dotenv
AGENT_PLATFORM_REDIS_URL=rediss://broker_user:PASSWORD@valkey.prod.example:6379/0?ssl_cert_reqs=required
AGENT_PLATFORM_WORKER_BROKER_CLUSTER_ENABLED=true
AGENT_PLATFORM_WORKER_BROKER_HASH_TAG=agent-platform-prod
AGENT_PLATFORM_LIST_CACHE_ENABLED=true
AGENT_PLATFORM_LIST_CACHE_URL=rediss://cache_user:PASSWORD@valkey.prod.example:6379/0?ssl_cert_reqs=required
AGENT_PLATFORM_LIST_CACHE_CLUSTER_ENABLED=true
```

### 可选默认 Grafana MCP 只读连接

如需向有数据读取权限的策略 LLM 节点与 Agent 默认提供只读 Grafana MCP 查询能力，注入以下环境变量并重启进程：

- `AGENT_PLATFORM_GRAFANA_MCP_URL`：Grafana MCP Streamable HTTP 端点（例如 `https://grafana-mcp.example.com/mcp`）。
- `AGENT_PLATFORM_GRAFANA_MCP_TOKEN`：Bearer 令牌原值（不含 `Bearer ` 前缀）。
- `AGENT_PLATFORM_GRAFANA_MCP_CA_FILE`：可选，目标使用私有 CA 时指定受控 PEM 证书路径；留空则使用系统信任链。

留空 `AGENT_PLATFORM_GRAFANA_MCP_URL` 或 `AGENT_PLATFORM_GRAFANA_MCP_TOKEN` 即停用默认连接。

## 3. 新库初始化与首次登录

组合容器先在 PID 1 完成数据库迁移，再启动 Supervisor 和各服务。独立部署时每个角色仍在就绪前执行 prepare。旧库迁移期间尚无 HTTP 监听，请给 Kubernetes startupProbe 预留全部首次初始化时间。角色已启动但仍处于 STARTING 时，存活探针核对进程身份和启动宽限，就绪探针继续拒绝流量。超过宽限后角色记为 STALE，两种探针都返回 503。PID 1 在数据库准备期间收到 SIGTERM 或 SIGINT 会取消操作并以状态 1 退出，重启从已提交步骤继续。低权限 MySQL 账号部署先用迁移账号执行 initialize 和只读 schema preflight，再切回日常账号并关闭自动迁移，详见[低权限升级步骤](../sql/README.md)。

1. 准备空应用库并配置连接。各角色在就绪前自动建表、补齐增量、回填投影和初始化持久化。旧库先备份并停止旧实例写入，详见[迁移说明](../sql/README.md)。
2. 选择以下任一方式创建首次管理员。
   - **无人值守初始化**：注入 `AGENT_PLATFORM_BOOTSTRAP_USERNAME` 与 `AGENT_PLATFORM_BOOTSTRAP_PASSWORD`，运行 `uv run python -m agent_platform.bootstrap.initialize`。
   - **网页首次设置**：临时限制 `/setup` 访问来源，设置 `AGENT_PLATFORM_WEB_SETUP_ENABLED=true` 且留空 `AGENT_PLATFORM_BOOTSTRAP_PASSWORD`，在管理台完成设置后将开关恢复为 `false` 并重启 API。

## 4. Kubernetes 探针与 Prometheus 监控

- 默认镜像通过 Apollo 入口分别启动 control、rule、agent。`AGENT_PLATFORM_WORKER_{CONTROL,RULE,AGENT}_CONCURRENCY` 默认依次为 1、2、2。旧 `AGENT_PLATFORM_WORKER_CONCURRENCY` 仅为 rule 和 agent 提供回退值，需重新核算总进程与连接预算。绕开镜像入口时请按[启动说明](../src/agent_platform/entrypoints/worker/README.md)显式启用隔离。
- 组合容器探针与优雅停机参考 [`deploy/kubernetes/combined-runtime.patch.yaml`](../deploy/kubernetes/combined-runtime.patch.yaml)：
  - 存活探针：`GET /health/live`
  - 就绪探针：`GET /health/ready`
- Prometheus 指标端点：`GET /metrics`（通过内网按 Pod 单独抓取），参考 [`deploy/monitoring/api-servicemonitor.example.yaml`](../deploy/monitoring/api-servicemonitor.example.yaml) 与 [`deploy/prometheus/scrape-example.yaml`](../deploy/prometheus/scrape-example.yaml)。
  - HTTP 指标：`agent_platform_http_requests_total`、`agent_platform_http_request_duration_seconds`、`agent_platform_audit_write_failures_total`
  - 业务指标：`agent_platform_*` 与 `agent_platform_metrics_enabled`

## 5. 发布前检查清单

```sh
uv sync --locked
pnpm --dir web install --frozen-lockfile
uv run ruff check src tests tools
uv run mypy src/agent_platform
uv run python -m tools.schema_export --check
uv run pytest tests/unit -q
pnpm --dir web api:check
pnpm --dir web typecheck
pnpm --dir web lint
pnpm --dir web test
pnpm --dir web build
```
