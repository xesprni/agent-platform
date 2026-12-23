# Agent Platform

**Visual Risk Decision Engine & AI Agent Governance Platform**

Agent Platform 是一个融合**可视化规则引擎（ZEN / JDM）**、**受治理 AI 智能体（Deep Agents）**与**多源数据取证**的一体化风控与决策编排平台。通过统一管理台集中管理策略画布、数据连接、变更审核与发布、流量灰度、运行 Trace、Agent 会话、计划任务和结果投递。

## 核心特性

- **可视化决策编排（DAG + ZEN/JDM）**：支持上下文、多源取数、特征聚合、条件分支/汇合、并行 JDM 决策表、受控 LLM 节点、固定版本策略调用与已发布 Agent 节点；前端内置真实 `@gorules/jdm-editor` 可视化决策表编辑器。
- **受治理 AI 智能体（Deep Agents）**：支持多模型供应（OpenAI / Anthropic / OpenAI-Compatible 等）、固定版本 Skill、MCP 工具白名单、数据库账号执行工具（`database.execute`）、人工审批中断与恢复（`WAITING_APPROVAL`），所有工具调用留存持久回执。
- **[Agent CLI 快速接入](docs/agent-cli.md)** 支持在隔离环境探测 CLI、验证模型、保存私有草稿，以及显式更新受管连接。
- **多源连接与取证**：内置 MySQL、PostgreSQL、Apache Doris（2.x / 4.x）、ClickHouse、StarRocks、SQL Server、HTTP、Kafka 与 MCP 连接器，配置版本与加密凭据（Fernet）严格分离，执行过程保留不可变取数快照。
- **完整的审核发布与运行治理**：配置与历史统一保存在 MySQL（SQLAlchemy 2.x Async ORM），支持草稿修订 CAS、固定样例检查门禁、历史快照回放、人工审批、按比例流量灰度（Rollout）以及完整节点级 Trace。
- **企业级安全与鉴权**：RS256 JWT + HttpOnly Refresh Cookie + CSRF + TOTP MFA + 失败锁定 + 对外应用 Bearer 凭证（`/rpc-api/riskcenter`）+ 脱敏访问日志与 Prometheus 指标（`GET /metrics`）。
- **开箱即用的离线示例**：内置纯合成的 [`examples/withdrawal-risk/`](examples/withdrawal-risk/README.md) 提现风控演示（6 个 JDM 规则集、27 条规则、40 个正向/边界样例与 7 个错误样例），支持离线验证与一键安装到本地管理台。

## 技术栈

| 层级 | 主要技术 |
| --- | --- |
| **后端 API 与服务** | Python 3.12、FastAPI、SQLAlchemy 2.x Async ORM（MySQL 8.0.19+ / 8.4）、Pydantic v2 |
| **异步执行与消息** | Celery、Redis / Valkey Cluster、aiokafka、Supervisor（组合容器模式） |
| **规则引擎与 Agent** | `zen-engine`、`deepagents`、`langgraph-checkpoint-mysql`、MCP (`mcp`)、`sqlglot` |
| **前端控制台** | React 18、TypeScript、Vite、Tailwind CSS、shadcn/ui、`@gorules/jdm-editor`、CodeMirror 6 |

## 5 分钟本地快速启动

### 前置依赖

- Python 3.12 + [`uv`](https://docs.astral.sh/uv/)
- Node.js `^22.22.2 || ^24.15.0 || >=26.0.0`（本地推荐版本见 [.node-version](.node-version)） + [`pnpm`](https://pnpm.io/)
- Docker（用于本地 MySQL 8.4 与 Redis 7）

### 1. 安装依赖与启动基础服务

```sh
uv sync --locked
pnpm --dir web install --frozen-lockfile
docker compose -f deploy/compose.services.yml up -d --wait
cp env.example .env
```

### 2. 生成密钥并初始化数据库

生成 `AGENT_PLATFORM_SECRET_KEY` 和 `AGENT_PLATFORM_CREDENTIAL_KEY` 填入 `.env`：

```sh
uv run python -c 'import secrets; print(secrets.token_urlsafe(48))'
uv run python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
chmod 600 .env
```

生成 RS256 签名密钥并初始化空库表结构：

```sh
install -d -m 700 var/auth-keys
uv run python -m agent_platform.entrypoints.signing_key_init \
  --private-file var/auth-keys/private.pem --public-file var/auth-keys/public.pem
uv run --env-file .env python -m agent_platform.bootstrap.schema create --url-env AGENT_PLATFORM_DATABASE_URL
uv run --env-file .env python -m agent_platform.bootstrap.schema check --url-env AGENT_PLATFORM_DATABASE_URL
```

> 也可直接使用 `sql/schema.sql` 导入空库，详见 [SQL 安装说明](sql/README.md)。

### 3. 启动服务与前端控制台

如需使用网页首次设置管理员账号，请在 `.env` 中临时开启 `AGENT_PLATFORM_WEB_SETUP_ENABLED=true`（并在设置完成后关闭）；本地开发可按需设置 `AGENT_PLATFORM_LOCAL_DEV_SKIP_MFA=true` 以在回环地址跳过 MFA。

```sh
# 终端 1：API
uv run uvicorn agent_platform.api.app:create_app --factory --host 127.0.0.1 --port 8080 --loop asyncio --no-access-log

# 终端 2：Celery Worker
uv run celery -A agent_platform.entrypoints.worker.celery_app:app worker --pool=prefork --concurrency=2 -Q rule,agent,control

# 终端 3：Celery Beat
uv run celery -A agent_platform.entrypoints.worker.celery_app:app beat

# 终端 4：前端开发服务器
pnpm --dir web dev
```

打开 `http://127.0.0.1:5173` 访问管理台。设置 `AGENT_PLATFORM_API_DOCS_ENABLED=true` 后可在 `http://127.0.0.1:8080/docs` 查看交互式 OpenAPI 文档。

### 4. 运行离线提现风控示例

无需数据库或外部服务即可离线验证 6 个 JDM 决策表与 47 个合成样例：

```sh
uv run python examples/withdrawal-risk/run_example.py
```

启动本地管理台后，可将其安装为草稿并在画布/决策表编辑器中查看和模拟：

```sh
uv run python examples/withdrawal-risk/run_example.py --install
```

## 常用开发与校验命令

```sh
# 后端代码检查、类型检查、Schema 一致性与单元测试
uv run ruff check src tests tools
uv run mypy src/agent_platform
uv run python -m tools.schema_export --check
uv run pytest tests/unit -q

# 前端契约校验、类型检查、Lint、单测与生产构建
pnpm --dir web api:check
pnpm --dir web typecheck
pnpm --dir web lint
pnpm --dir web test
pnpm --dir web build
```

## 文档导航

- [项目架构规划](docs/project-architecture.md)
- [数据库表结构设计](docs/database-design.md)
- [生产部署指南](docs/deployment-guide.md)
- [SQL 建表与初始化说明](sql/README.md)
- [提现风控完整示例](examples/withdrawal-risk/README.md)
- [前端设计规范](DESIGN.md)与[产品上下文](PRODUCT.md)

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
