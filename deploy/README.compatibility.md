# 数据库版本兼容矩阵

本目录的 `compose.compatibility.yml` 和 `python -m tools.database_compatibility` 仅用于独立本机验收，不会改变现有 `compose.services.yml`、`compose.doris.yml` 或已有实例。工具不运行 Docker、不建库、不清空目标。平台结构仍由 统一 ORM 空库入口初始化；第三方 Saver/Store 仍由锁版 SDK setup 管理。

## 范围与准备

目标版本线为 Doris 2.0/2.1/4.0/4.1、MySQL 8.0（完整平台最低 8.0.19）和 8.4。SQL Server 连接适配使用 `mssql+aioodbc` 与 Microsoft ODBC Driver 18，但本矩阵不包含可分发的 SQL Server 实例。启用 `kind=sqlserver` 前，服务镜像需有 unixODBC，宿主需安装 ODBC Driver 18 并把签发 CA 放入系统证书库；若这些前置条件或隔离实例缺失，应记录环境阻塞，不能把离线测试当作真实兼容通过。每个矩阵项固定具体补丁镜像和实际服务构建，逐项串行运行；未执行版本、缺环境、跳过或失败都不能记为兼容通过。

镜像标签、架构和 FE/BE 实际构建需要在运行前核对。已找到的候选包括 `apache/doris:fe-2.1.11` / `be-2.1.11`、`fe-4.0.0` / `be-4.0.0` 和 `fe-4.1.0` / `be-4.1.0`。Doris 2.0.15 使用贡献者发布的 `selectdb/doris.fe-ubuntu:2.0.15` / `selectdb/doris.be-ubuntu:2.0.15`，不能称作 Apache 官方镜像，须叠加下述专用入口。MySQL 候选为 `mysql:8.0.19`、`mysql:8.0.44`、`mysql:8.4`，其中 8.0.19 需要 amd64，标签 `8.4` 的实际补丁必须记录。以上只是配置候选，不代表本项目测试已通过。

开始前检查 Docker 可用内存、空闲端口与网络地址。此环境不挂已有数据卷。默认端口只绑定本机：MySQL 23306、Redis 23379、Doris FE 29030，独立 Doris 网段为 `10.247.86.0/24`。只停止或删除本轮明确创建的独立 project，不能为腾资源停止其他任务或业务环境。

## 启动本次独立环境

示例密码仅供本机临时验收，不用于生产。以下命令是操作方式，不是已经执行的证据。

```sh
# 每个版本使用唯一 project。8.0.19 没有原生 arm64，须明确 amd64。
AGENT_PLATFORM_COMPAT_MYSQL_IMAGE=mysql:8.0.19 AGENT_PLATFORM_COMPAT_MYSQL_PLATFORM=linux/amd64 \
  docker compose -p ap-db-compat-mysql8019 -f deploy/compose.compatibility.yml --profile mysql up -d mysql redis

AGENT_PLATFORM_COMPAT_DORIS_FE_IMAGE=apache/doris:fe-2.1.11 \
AGENT_PLATFORM_COMPAT_DORIS_BE_IMAGE=apache/doris:be-2.1.11 \
  docker compose -p ap-db-compat-doris2111 -f deploy/compose.compatibility.yml --profile doris up -d fe be

# 2.0.15 的发行镜像没有 init_fe.sh/entry_point.sh，必须使用版本专用入口。
docker compose -p ap-db-compat-doris2015 \
  -f deploy/compose.compatibility.yml -f deploy/compose.compatibility.doris20.yml \
  --profile doris up -d fe be
```

只读检查确认这组 2.0.15 镜像仍以 `/opt/apache-doris` 为工作目录，但只保留 `fe_entrypoint.sh` / `be_entrypoint.sh` 等 K8S 脚本，镜像声明中的旧默认脚本不存在。专用 override 直接调用发行包的 `start_fe.sh --console` / `start_be.sh --console`，明确关闭 FQDN 模式并使用本轮固定 IP。BE 在 FE 健康后读取 `SHOW BACKENDS`，仅在本轮 BE 地址缺失时发送一次单条注册命令；确认丢失时直接失败，不循环重发，不修改通用连接器。

2.0.15 的 BE 发行脚本还要求 Docker VM 的 `vm.max_map_count >= 2000000`、文件描述符上限至少 60000、无 swap。override 仅设置自己容器的 nofile 65535，不修改宿主或 Docker VM 的 sysctl/swap；不满足的前置条件应记录为环境阻塞。

`AGENT_PLATFORM_COMPAT_MYSQL_PLATFORM` / `AGENT_PLATFORM_COMPAT_DORIS_PLATFORM` 默认 `linux/arm64`，在 amd64 宿主明确覆盖为 `linux/amd64`。同一端口只能有一个版本占用，切换前只关闭上一个明确创建的 project；不要重用已有服务的 project 名称或卷。

FE 默认堆 512MiB、容器 1GiB；BE 默认 JNI 堆 256MiB、内部额度 1792MiB、容器 2GiB，仅适合短期小样本。2026-10-29 的独立 Doris 4.1 启动验证发现 BE RSS 已约 1.13GiB，内部额度 1GiB 会连 4KiB INSERT 分配都拒绝，因此不采用低于启动驻留内存的配置。可分别通过 `AGENT_PLATFORM_COMPAT_DORIS_FE_HEAP`、`AGENT_PLATFORM_COMPAT_DORIS_FE_MEMORY`、`AGENT_PLATFORM_COMPAT_DORIS_BE_HEAP`、`AGENT_PLATFORM_COMPAT_DORIS_BE_INTERNAL_MEMORY`、`AGENT_PLATFORM_COMPAT_DORIS_BE_MEMORY` 覆盖；外层容器额度必须给原生内存留空间。MySQL 预算由 `AGENT_PLATFORM_COMPAT_MYSQL_MEMORY` / `AGENT_PLATFORM_COMPAT_MYSQL_CPUS` 控制。各版本仍须实际验证该预算；资源不足应记录环境限制，不改变未知回执分类或重发 SQL。

端口可通过 `AGENT_PLATFORM_COMPAT_MYSQL_PORT` / `AGENT_PLATFORM_COMPAT_REDIS_PORT` / `AGENT_PLATFORM_COMPAT_DORIS_PORT` 修改。Doris 变更网段时同时设置 `AGENT_PLATFORM_COMPAT_DORIS_SUBNET`、`AGENT_PLATFORM_COMPAT_DORIS_FE_IP`、`AGENT_PLATFORM_COMPAT_DORIS_BE_IP`，避免与其他网络重叠。

## 明确准备数据库

测试目标只从命令指定的环境变量读取，必须为带明确端口的本机 `mysql+asyncmy` 地址；不从平台地址派生外部源。通过受保护环境注入 URL，命令行只写变量名，避免密码出现在进程参数或报告中。

- 外部源 `COMPAT_SOURCE_URL`：隔离测试账号，账号执行 fixture 会创建随机外部库和 writer/reader，结束只清理自己的对象。
- 应用 `COMPAT_PLATFORM_URL`：本轮专属 schema，先通过统一空库建表和 SDK 初始化，平台与结果表同库；不能指向预览业务库。
- Redis `COMPAT_REDIS_URL`：本轮独立 Redis 的明确本机端口。

平台组会把这几个明确目标映射为现有 `AGENT_PLATFORM_DATABASE_URL`、`AGENT_PLATFORM_REDIS_URL`。其他 Settings 密钥仍须由受控环境配置；工具不会输出密钥。工具本身不执行初始化或数据库清理。

## 按版本运行

连接器组只验证来源，不代表平台完整能力通过：

```sh
uv run python -m tools.database_compatibility \
  --target mysql --expected-version 8.0.19 --database-url-env COMPAT_SOURCE_URL \
  --suite connectors --output artifacts/database-compatibility

uv run python -m tools.database_compatibility \
  --target doris --expected-version 2.1.11 --database-url-env COMPAT_DORIS_URL \
  --suite connectors --suite faults --output artifacts/database-compatibility
```

MySQL 平台组覆盖 ORM 标识/事务、Saver/Store 恢复、执行回执和 MySQL/Redis 结果出口；Doris 平台组分别运行授权服务证据与真实 DeepAgents/Saver→统一 `database_execute`→Doris 账号执行链路。Doris SDK 链路还需要显式 `AGENT_PLATFORM_TEST_MYSQL_ADMIN_URL`，用于 fixture 创建自己的随机平台 schema；不从已有平台配置推导管理员目标，只选择 Doris 参数，避免 MySQL 参数缺环境的跳过冒充通过：

```sh
uv run python -m tools.database_compatibility \
  --target mysql --expected-version 8.4 --database-url-env COMPAT_SOURCE_URL \
  --suite connectors --suite platform \
  --platform-url-env COMPAT_PLATFORM_URL \
  --redis-url-env COMPAT_REDIS_URL --output artifacts/database-compatibility
```

安装组要求明确设置 `AGENT_PLATFORM_RUN_SQL_INSTALLATION_TEST=1` 和全新空目标 `AGENT_PLATFORM_SQL_IMPORT_URL`；可选 `AGENT_PLATFORM_SCHEMA_CREATE_TEST_URL` 用另一个空测试库验证 ORM 初始化。测试隔离不改变产品单库部署。SQL从ORM离线生成，无需源库。用例拒绝非空目标，不会删除已有数据；官方 MySQL 客户端由 `AGENT_PLATFORM_SQL_MYSQL_CONTAINER` 指向明确容器。

安装用例包含初始化和真实登录，须另行提供满足当前部署安全契约的 `AGENT_PLATFORM_BOOTSTRAP_PASSWORD`、`AGENT_PLATFORM_JWT_PRIVATE_KEY_FILE` 及其对应有效签名配置，以及独立的 `AGENT_PLATFORM_SECRET_KEY` / `AGENT_PLATFORM_CREDENTIAL_KEY`。私钥使用本轮专属受限临时文件，不能借用其他预览实例的秘密；参数含义与初始化方式沿用项目部署说明。缺少这些配置导致的失败仍需如实记录，换新空导入库补齐后才能重跑安装。然后运行：

```sh
uv run python -m tools.database_compatibility \
  --target mysql --expected-version 8.0.19 --database-url-env COMPAT_SOURCE_URL \
  --suite installation --output artifacts/database-compatibility
```

预期版本支持 `major.minor` 或精确 `major.minor.patch`。Doris 验证实际 FE/BE 存活构建，不以兼容握手的 MySQL 版本冒充 Doris；MySQL 通过 SQLAlchemy 表达式读取真实版本。安装组四个目标均需匹配本次预期版本。

## 报告、失败与清理

每次运行在输出根下创建唯一目录，`report.json` 记录目标、预期/实际版本、所选测试组及成功/失败/错误/跳过计数。只有所有所选用例完成且无跳过时返回 `passed` 和退出码 0。报告不保存 URL、驱动错误或 pytest 失败正文；需要诊断时在受控环境直接重跑对应固定用例，避免公开原始日志。原始 JUnit 仅用于私有临时解析，随后删除。

总 deadline 默认 1800 秒，`--timeout-seconds` 允许 1–3600 秒。超时或取消终止本工具建立的 pytest 进程组，但不声称源端副作用已回滚；未知结果仍需按原回执契约核验。不要为了绿灯自动重发可能已执行的 SQL。

结束后核对本轮 project 名称再执行该 project 的 `down`，本 Compose 没有数据卷，删除容器即丢弃本轮数据。保留报告中的镜像来源与实际构建说明；生产部署、TLS、多副本和容量均不由此矩阵证明。
