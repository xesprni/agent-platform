# Agent Platform

面向企业团队的 Agent 编排、对话与工作流平台。团队可以把模型、技能、知识库和数据源装配成 Agent，在同一管理台编排规则、审核变更、发布版本并追踪每次执行。先用[项目审批示例](examples/project-approval/README.md)试跑一条从输入校验到决策输出的流程，全部使用合成数据。

## 1.0.1 功能导航

- 中小企业团队从极简工作台开始对话、接入工具和安排自动化。工作流、投递、数据源与安全策略在「高级能力」中展开。
- [助手团队与 A2A 协作](docs/a2a-bots.md)（`/bots`）支持角色主页、伙伴交接、任务确认和答复恢复。
- [OpenViking 分层知识库](docs/knowledge-openviking.md)（`/knowledge`）支持目录、摘要、概览、原文与语义检索，保留旧版问答和技能入口。
- [系统维护](docs/system-updates.md)默认关闭调试显示。具备权限的管理员可开启调试查看脱敏日志，配置发布签名与宿主执行器后可在单机 Docker Compose 部署中确认一键更新。
- [健豪企业咨询有限公司官网](website/README.md)在 `website/` 独立构建，管理台仍在 `web/`。

## 运行架构

| 入口与组件 | 职责 |
| --- | --- |
| React 管理台与 FastAPI | 管理接口使用 `/admin/platform`，应用接入使用 `/rpc-api/platform`。在 `/about` 查看能力与构建信息 |
| Agent 与对话 | Deep Agents 使用固定的模型、技能和知识库绑定，按权限调用 MCP 与数据库工具。支持人工审批、继续执行与工具回执 |
| [Agent CLI](docs/agent-cli.md) | 在 `/agent-cli` 按地区查看 11 个预设。Qwen Code、Kimi Code CLI、腾讯 CodeBuddy 和四款国际 CLI 支持独立 API Key，获准的 Kimi 与 Codex 支持本人设备码登录、续登和切换。iFlow、TRAE、Cursor CLI、Aider 仅验版。升级先验版、验证模型，再显式提交 |
| 工作流与规则引擎 | 数据集合、取数、特征、分支与 ZEN 决策表共享画布。支持 API、定时扫描和 Kafka 触发、运行回放与结果投递。历史名单保留存储和快照读取兼容 |
| 执行与存储 | Celery 通过 Redis 调度 rule、agent、control 队列。MySQL 或 SQL Server 保存版本、运行、审计、结果和 Agent 状态。外部数据源独立配置 |

## 本地快速启动

需要 Python 3.12、uv、[项目指定的 Node.js](.node-version)、pnpm 和 Docker Compose。以下命令从仓库根目录执行。Compose 启动数据库与 Redis。API、Worker 和管理台在本机启动，便于独立调试。

```sh
uv sync --locked
pnpm --dir web install --frozen-lockfile
test -f .env || cp env.example .env
chmod 600 .env
```

### 1. 选择一组服务

**MySQL 8.4** 使用 [env.example](env.example) 的本地连接设置，默认端口为 13306，Redis 为 16379。

```sh
docker compose -f deploy/compose.services.yml up -d --wait
```

**SQL Server 2022** 需要本机安装 Microsoft ODBC Driver 18 for SQL Server。通过受控环境提供 `MSSQL_SA_PASSWORD`。下面的辅助服务为首次安装创建目标库，默认端口 11433。Redis 也使用 16379，两组服务请择一启动。

```sh
docker compose -f deploy/compose.sqlserver.yml up -d --wait sqlserver redis
docker compose -f deploy/compose.sqlserver.yml run --rm create-database
```

在 `.env` 设置 `AGENT_PLATFORM_DATABASE_ENGINE=sqlserver` 和 `AGENT_PLATFORM_DATABASE_URL=mssql+aioodbc://sa:PASSWORD@127.0.0.1:11433/agent_platform?Encrypt=yes&TrustServerCertificate=yes`。用百分号编码后的本机密码替换占位符。仅本机开发使用测试证书和管理员账号。

两种引擎都无需手工执行 SQL。保留 `AGENT_PLATFORM_DATABASE_AUTO_MIGRATE=true` 时，服务在就绪前加锁、初始化选定库的表和 SDK 状态，按版本升级已有库。生产升级前备份整库。受限权限、证书与显式 DBA 模式见[应用库部署](sql/README.md)。

### 2. 配置身份与密钥

首次安装在私密终端生成两个独立随机值，依次填入 `.env` 的 `AGENT_PLATFORM_SECRET_KEY` 和 `AGENT_PLATFORM_CREDENTIAL_KEY`。各服务使用同一组密钥，妥善备份。已部署实例保留原值，否则既有凭据可能无法解密。

```sh
uv run python -c 'import secrets; print(secrets.token_urlsafe(48))'
uv run python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
install -d -m 700 var/auth-keys
uv run python -m agent_platform.entrypoints.signing_key_init \
  --private-file var/auth-keys/private.pem --public-file var/auth-keys/public.pem
```

首次在回环地址临时设置 `AGENT_PLATFORM_WEB_SETUP_ENABLED=true`，从网页创建管理员并完成 MFA 设置。成功后关闭该开关并重启 API。无人值守安装参见[部署指南](docs/deployment-guide.md)。

### 3. 分终端启动

```sh
uv run uvicorn agent_platform.api.app:create_app --factory --host 127.0.0.1 --port 8080 --loop asyncio --no-access-log

uv run celery -A agent_platform.entrypoints.worker.celery_app:app worker --pool=prefork --concurrency=2 -Q rule,agent,control

uv run celery -A agent_platform.entrypoints.worker.celery_app:app beat

pnpm --dir web dev
```

访问 [管理台](http://127.0.0.1:5173)。如需本地交互文档，配置 `AGENT_PLATFORM_API_DOCS_ENABLED=true`，重启后访问 [OpenAPI](http://127.0.0.1:8080/docs)。Kafka 接入、结果投递及组合镜像运行方式见[部署指南](docs/deployment-guide.md)。

## 开发验证与隔离

先在本地离线运行项目审批示例。它包含六个规则集、40 个正向与边界样例及 7 个拒绝样例。后续可按示例说明将草稿安装到专用开发租户。

```sh
uv run python examples/project-approval/run_example.py
uv lock --check
uv run ruff check src tests tools
uv run mypy src/agent_platform tests/conftest.py
uv run python -m tools.schema_export --check
uv run pytest tests/unit -q
pnpm --dir web api:generate
pnpm --dir web api:check
pnpm --dir web typecheck
pnpm --dir web lint
pnpm --dir web test --maxWorkers=4
pnpm --dir web build
uv build
docker build -t agent-platform:local .
```

集成测试只使用专用空库、隔离的 Redis 和合成凭据。生产环境启用 HTTPS、Secure Cookie、受信来源、MFA 和最小权限，限制外部源及模型网络出口。凭据与配置版本分开保存，禁止向前端、审计或日志输出密钥。CLI 默认没有获准镜像，需另外部署 Linux rootless Podman。[接入指南](docs/agent-cli.md)列出镜像审批、认证范围、回收与过期处理。

继续阅读[文档索引](docs/README.md)、[前端规范](DESIGN.md)和[开发约定](AGENTS.md)。本项目采用 [MIT License](LICENSE)。
