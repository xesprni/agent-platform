# 系统维护与签名镜像更新

本页适用于 1.0.1 的 Linux 单机 Compose 部署。管理员可以只开日志、只开版本检查，或进一步开通手动确认安装。没有后台检查计划。未配置时，打开管理台不会访问发布站。

## 工作台和调试

- 登录后从 `/` 进入工作台。对话、工具接入、知识与技能、自动化任务、系统设置常驻。专业目录可展开「高级能力」，原有深链接仍然可用。`web/src/app/navigation.ts` 在接入入口后预留了 `botNavigation`，集成时登记 `/bots` 和权限并装配对应路由。
- 顶栏与「系统设置」共用调试开关。默认关闭，浏览器以 `agent-platform.debug-mode` 记录开关，开启时另以 `agent-platform.debug-owner` 绑定租户和账号标识。同源标签页同步切换，退出、切号或无匹配身份时清除偏好。隐私设置禁用存储时只在当前页面生效。普通模式显示处理建议和结构化业务结果，调试模式展示错误码、追踪号、修订证据和 JSON 原文。编辑配置与确认安装需要的完整摘要仍然可用。
- 此偏好只影响展示，不会提高日志级别、改变服务端权限或清除草稿。共用终端排查结束请关掉开关。维护接口仅接受部署租户（`AGENT_PLATFORM_BOOTSTRAP_TENANT_ID`）的授权人工会话。只有拥有 `security.audit.read` 的管理员能读取本副本的日志，只有拥有 `security.manage` 的管理员能检查、提交与查询更新。两者均为主机级运维权限，日志包含其他租户的运行标识，勿授给租户普通成员。

### 文件日志

API、Celery Worker、Beat、Kafka 入口、投递进程与 MCP 共用以下配置。在容器中默认目录为 `/app/var/logs`。多进程使用同一应用 UID，单机本地文件系统须支持 POSIX `flock`、原子改名和 `O_NOFOLLOW`。多副本分别挂载本地卷并在对应副本查询。目录和父路径只允许部署方管理，勿用符号链接或允许其他用户写入。

| 环境变量 | 默认值 | 含义 |
| --- | --- | --- |
| `AGENT_PLATFORM_LOG_DIR` | `var/logs` | 启动时报告目录。无法创建时输出固定告警并保留控制台日志 |
| `AGENT_PLATFORM_LOG_MAX_BYTES` | 20971520 | 每个角色的单文件轮转阈值，1024 至 1073741824 字节 |
| `AGENT_PLATFORM_LOG_BACKUP_COUNT` | 10 | 每个角色保留 1 至 99 份历史文件 |
| `AGENT_PLATFORM_LOG_LEVEL` | `INFO` | 还可选 DEBUG、WARNING、ERROR、CRITICAL |

`bootstrap/file_logging.py` 按角色写 UTF-8 JSON 行，在调用线程先按白名单脱敏，再写入每进程最多 2048 条的内存队列。消费线程每次写入都重新打开稳定的角色锁，锁内检查大小、轮转并追加。目录须属于运行账号且组与其他用户不可写，新文件权限 0600。队列满时丢弃新记录并累计计数，每 30 秒最多告警一次。派生子进程前暂停入队，正常排空后重启父进程写入线程。子进程关闭继承的写入描述符，使用全新队列，首次写入或 Worker 初始化时独立启动。显式刷新、派生和停机分别有 2 秒总预算，超时会丢弃积压、尝试向标准错误输出一次告警。若写盘仍未结束，父进程沿用原线程，避免双写。强制终止可能丢失尚未写出的记录。进程指标独立输出到控制台，不计入文件轮转。每项包含 UTC 时间、角色、级别、模块、行号、可信追踪号及事件名。只提取预先批准的请求模板、状态、耗时等字段，复用认证文本脱敏规则。未批准的自由文本、Cookie、口令、密钥、设备码、命令输出、异常栈和任意嵌套对象一律不写，未知消息只保留事件位置。控制台与数据库审计保持原有独立策略。请监测磁盘和写入告警，默认六个角色合计需预留约 1.3 GiB。

开启调试后进入「系统设置 → 系统日志排查」。所有相对路径均以 `/admin/platform` 为前缀。使用管理台登录会话，勿在 URL 放凭据。访问前写入现有安全审计表，只保存动作、受管文件名和审计上下文，不保存关键词。

- `GET /diagnostics/logs` 仅列出 api、worker、beat、kafka、delivery、mcp 的 `.log` 及 `.log.1` 至 `.log.99` 文件。打开目录和文件均拒绝软链，核验普通文件、当前 UID、单一硬链接以及 0600 或 0640 权限。
- `GET /diagnostics/logs/search?file=api.log&level=INFO&keyword=completed&limit=100` 可再指定 `trace_id`，组合条件同时满足。最新行在前，下一页传回 `before` 字节游标，空页也可有下一页。最多 500 行，每页最多扫描 2 MiB，结果不超过 512 KiB，忽略异常行和超过 64 KiB 的单行。轮转后请重新选择历史文件并从尾部查起。
- `GET /diagnostics/logs/download?file=api.log` 按已打开描述符与初始大小流式发送，不持续追踪追加。离线文件仍含诊断标识，请按组织要求保管和销毁。

## 发布站

只在受保护的离线签名环境生成私钥。发布工具依赖本仓库 Python 3.12 与 `uv sync --locked`。以下路径和域名均为示意。示例镜像摘要不可部署，`manifest.example.json` 与 `manifest.example.pub` 只用于验证 1.0.1 格式。生产环境自行生成独立密钥并从可信渠道向两端分发公钥。

```sh
umask 077
mkdir -p "$HOME/.agent-release"
uv run python -m tools.release_manifest --generate-key \
  --key "$HOME/.agent-release/ed25519.key" > "$HOME/.agent-release/public.b64"
cp deploy/update-server/release.example.json "$HOME/.agent-release/release.json"
```

将输入 JSON 改为实际发布记录。协议字段 `schema_version` 必须是整数 1，`expires_at` 必须为明确的 UTC 失效时间，例如 `2027-01-05T00:00:00Z`。生产发布应选短有效期，定期重新签发，确保主机时钟同步。API 与宿主都会拒绝过期清单，下载后切换前再次检查。示例文件到期后应以新时间重新签名。`version`、`minimum_version` 为完整 SemVer，`published` 为日历日期，`changelog` 为面向使用者的说明，`security_required` 标注安全优先级。`image` 必须是批准的完整仓库地址加 `@sha256:` 和 64 位小写十六进制摘要，不允许 tag。确认新旧应用均能读写升级后的数据库且具备恢复方案后，才可设置 `database_backward_compatible` 为布尔值 true。发布方需实际验证兼容性，签名只能证明声明来自受信任的发布者。

```sh
uv run python -m tools.release_manifest \
  --key "$HOME/.agent-release/ed25519.key" \
  --release "$HOME/.agent-release/release.json" \
  --prefix registry.example.com/team/platform \
  --output "$HOME/.agent-release/manifest.json"
```

工具拒绝覆盖私钥和输出。Ed25519 签名输入为 ASCII 前缀 `agent-platform/release/v1`、一个零字节以及 `release` 对象按键排序、UTF-8、无多余空白、非 ASCII 原样编码的紧凑 JSON。`signature` 是 Ed25519 签名的标准 Base64，公钥为 32 字节原始公钥的标准 Base64。整个信封最多 64 KiB。更换签名密钥时先通过可信运维渠道同时更换 API 和执行器公钥。

1. 在发布服务器安装 Nginx，配置域名、可信 TLS 证书与 [站点配置](../deploy/update-server/nginx.conf)。替换域名、证书路径、文档根。站点仅需静态读取 `/manifest.json`。
2. 只上传新生成的签名文件。在站点同一文件系统中将待发布文件设为 Nginx 可读后原子重命名为 `/srv/platform-releases/manifest.json`。私钥、口令、应用环境和签名目录绝不放入站点。
3. 用 `nginx -t` 验证站点，按服务器流程加载配置并检查 `curl --fail https://updates.example.com/manifest.json`。返回 200、无跳转、无压缩。不要关闭证书验证。

## API 配置和检查

将下面的检查配置加入平台运行环境。前缀为 JSON 字符串数组，按完整仓库或斜杠分隔的目录匹配。建议只批准目标仓库。可选安装配置位于下方。

```dotenv
AGENT_PLATFORM_UPDATE_SERVER_URL=https://updates.example.com/manifest.json
AGENT_PLATFORM_UPDATE_SIGNING_PUBLIC_KEY=<部署方公钥的标准Base64>
AGENT_PLATFORM_UPDATE_ALLOWED_IMAGE_PREFIXES=["registry.example.com/team/platform"]
AGENT_PLATFORM_UPDATE_TIMEOUT_SECONDS=10
```

只有点击「系统设置 → 系统更新 → 检查更新」或确认安装时才向发布站发请求。仅使用 `POST /system/updates/check`，GET 返回 405。拒绝 HTTP、URL 内凭据、代理、重定向和非公网目标。解析所有地址后进行平台出站检查，所有候选均通过检查后，按解析顺序固定连接 IP，保留原 Host 与 TLS SNI。连接失败才尝试下一地址，最多拨号前 4 个地址。解析、连接与读取共用总时限，默认 10 秒。禁止 NAT64 特殊网段。只有隔离测试环境（`AGENT_PLATFORM_ENVIRONMENT=TEST`）可给 API 设置 `AGENT_PLATFORM_UPDATE_TEST_PRIVATE_IPS` 精确地址 JSON 数组，例如 `["10.0.0.8"]`。STAGING 和 PROD 拒绝非空私网例外。回环、链路本地和云元数据等平台硬拦截仍有效。

同版及只变更构建后缀均无更新。旧版本、低于最低兼容版本、签名无效、未知字段、未批准的仓库或摘要一律拒绝。安全更新也需人工确认。检查成功返回当前版本、发布记录、可用性、执行器配置与进度。`GET /system/updates/status` 仅查询本机状态。每个 API 进程按租户与账号记录首次查看，在 60 秒内合并重复查看的审计，最多保留 512 个账号的节流记录。进度为空表示未配置或无法确认执行器状态。

## 启用单机安装

执行器拥有宿主 Docker 权限，按宿主管理员级别保护。仅支持固定项目、一个名为 `platform` 的组合服务与本机就绪端口。挂载受限 Unix 套接字目录到 API，**禁止向平台容器挂载 Docker 套接字、项目目录或发布私钥**。发行工具、宿主执行器与前端静态资源独立部署。执行器只更新平台应用镜像，不替换独立网页、执行器自身、数据库或 Redis 镜像。

1. 先按[部署指南](deployment-guide.md)准备数据库、Redis、认证、备份和可恢复的维护窗口。本次更新协议不接受旧的无时限清单、旧 IPC 签名或缺少宿主基线的状态文件。须在维护窗口同步部署前端、更新站、API 和执行器。首次以普通受控方式部署带有不可变 OCI 标签 `org.opencontainers.image.version` 且支持 `X-Platform-Version` 就绪响应头的版本（本次为 1.0.1）。缺少合法 SemVer 标签、固定摘要或就绪头的旧镜像无法作自动更新起点。发布新镜像时须核对 Dockerfile 版本标签、应用包版本和清单完全一致。不要在切换期间清理旧镜像或同时运行其他部署脚本。
2. 宿主将受信任的本仓库发行源码安装在 `/opt/agent-platform`，以 Python 3.12 执行 `uv sync --locked`，服务账号需要读取源码和虚拟环境。为专用账号 `platform-updater` 准备本机 Docker CLI、Compose v2、拉取凭据及 Docker 权限。创建独立组 `agent-update`，示例 GID 19999，可替换。将 [systemd 示例](../deploy/updater/agent-updater.service) 安装为 `/etc/systemd/system/agent-updater.service`。服务运行目录 `/run/agent-updater` 由 systemd 创建，权限 0750，属主与组分别为该账号和专用组。父路径必须可信，无祖先软链。执行器检查套接字目录属主为自己的 UID，组不可写且其他用户无任何访问权。初次启动 Compose 前先以管理员运行 `install -d -m 0750 -o platform-updater -g agent-update /run/agent-updater`，以便事先挂载套接字目录。
3. 创建仅宿主执行器及管理员可写的 `/srv/agent-platform` 项目目录，确保目录、compose.yaml 和 image.env 属于执行器账号或 root，无路径软链且组和其他用户均不可写。复制 [Compose 示例](../deploy/updater/compose.example.yaml) 为 `compose.yaml`，将 `group_add` 调整为实际 GID。`image.env` **只含一行** `PLATFORM_IMAGE=registry.example.com/team/platform@sha256:<当前实际摘要>`。项目名、服务、端口、镜像变量和环境文件需与示例一致，勿使用外部覆盖文件或 shell 变量改写镜像。应用使用独立 `platform.env`，写入常规平台配置、前述检查配置和以下两项。套接字凭据应由密钥管理器或 `openssl rand -hex 32` 独立生成，两端同值且至少 32 个无空白的可打印 ASCII 字符。环境文件权限 0600。

```dotenv
AGENT_PLATFORM_UPDATE_EXECUTOR_SOCKET=/run/agent-updater/update.sock
AGENT_PLATFORM_UPDATE_EXECUTOR_TOKEN=<两端共享的随机十六进制口令>
```

4. 将上述两项以及相同的 `AGENT_PLATFORM_UPDATE_SIGNING_PUBLIC_KEY` 与 `AGENT_PLATFORM_UPDATE_ALLOWED_IMAGE_PREFIXES` 写入仅管理员可读的 `/etc/agent-updater.env`。systemd 环境文件中的 JSON 数组可用外层单引号保留双引号。另加入以下宿主专用配置。健康超时和单条 Docker 命令超时以秒为单位。

```dotenv
AGENT_PLATFORM_UPDATE_PROJECT=/srv/agent-platform
AGENT_PLATFORM_UPDATE_HEALTH_PORT=8080
AGENT_PLATFORM_UPDATE_HEALTH_SECONDS=180
AGENT_PLATFORM_UPDATE_COMMAND_SECONDS=600
```

5. 首次部署在批准项目目录使用 `docker compose -f compose.yaml --env-file image.env config --quiet` 核验，按部署窗口使用 `docker compose -f compose.yaml --env-file image.env up -d --no-build platform`。请确保应用角色、调度器和健康检查按部署指南配置。核对起始镜像和版本后，以执行器账号在已注入宿主环境的源码目录仅首次执行 `uv run python -m deploy.updater --initialize`。该命令读取真实运行镜像并建立基线后退出，拒绝覆盖已有记录。随后以管理员运行 `systemctl daemon-reload` 和 `systemctl enable --now agent-updater.service`，也可使用相同环境与组身份执行 `uv run python -m deploy.updater`。套接字权限 0660，只读挂载整个目录以便重建套接字。管理台应显示执行器已连接。
6. 核对发布说明和备份，暂停任务，点击「一键更新」，二次确认目标版本与完整摘要。`POST /system/updates/apply` 只接收 `version`、`digest` 和上次检查的 `generation`。未配置执行器时，在写入更新审计和访问发布站前拒绝。已配置时 API 重新拉取验签并核验当前会话，先提交授权审计，再发送一次受理请求。执行器校验派生 Bearer、请求签名、清单、版本、仓库及一次性代号。受理后返回 202。4xx 拒绝保留原因，重新检查后才能再次确认。断连或 503 回执未知时只查询状态，避免重复操作。

### 本机指令认证

共享口令仅作 HMAC-SHA256 派生密钥，分别对 ASCII 域 `agent-platform/updater/bearer/v1` 和 `agent-platform/updater/signature/v1` 计算，前者以小写十六进制作为 Bearer，后者以原始字节作指令 HMAC-SHA256 密钥。指令签名输入依次是 `POST /apply`、换行、`X-Timestamp` 的十进制 Unix 秒、换行及原始请求体，结果以小写十六进制放在 `X-Signature`。时钟偏差最多 30 秒，窗口内重复代号也不再受理。

### 状态、回退与故障恢复

`deploy/updater/engine.py` 管理状态，`compose.py` 使用固定 argv 调用 Docker。项目锁阻止多个执行器，进程互斥锁与每次受理后更换的代号阻止并发重复命令。宿主 `.platform-update.json` 以 0600、临时文件同步及原子替换保存最近 16 条进度、成功安装版本 `installed_version`、摘要 `installed_image`、历史最高版本 `highest_installed_version` 和连续失败次数 `consecutive_failures`。

宿主从运行容器读取实际镜像 ID 和摘要引用，再按摘要执行 `docker image inspect`，要求镜像 ID、版本标签、image.env 和安装记录一致。以标签版本与历史最高版本中的较高者作为下限，目标必须严格更高，当前版本还需满足最低兼容要求。客户端版本与健康头只用于一致性核对，无法降低下限。API 重建后重新读取宿主进度。安全审计保留请求、批准与收到的受理回执，最终结果以宿主文件为准。

| 阶段 | 执行与恢复 |
| --- | --- |
| idle / checking | 校验唯一运行实例的真实镜像、环境文件与就绪版本，记录原摘要 |
| pulling | 按摘要拉取再核验目标 OCI 标签与签名版本完全一致。此阶段失败或宿主进程中断不会改动运行配置 |
| restarting / verifying | 先记录阶段，再原子替换 image.env，执行 `docker compose up -d --no-build --pull never --no-deps platform`。组合入口沿用 `prepare_database()`。核对实际镜像并轮询 `/health/ready` 的 200、ready 状态和对应版本。拒绝跳转、压缩和超过 16 KiB 的探针正文 |
| succeeded / rolled_back | 新版本通过才更新宿主版本记录并清零失败次数。切换失败、就绪超时或中途重启执行器时，恢复旧摘要，再次启动并验证旧版本。只有通过才报告已回退 |
| failed | 保留脱敏原因。回退也失败，或连续两次独立安装失败（包括成功回退），都会停止自动更新并要求人工核验 |

**回退只恢复镜像配置。** 自动迁移已提交的结构和业务数据不会被撤销。破坏兼容性的升级应走人工维护与数据库恢复方案。人工恢复时先停执行器并归档日志、状态和环境文件，核验磁盘、数据库兼容性、镜像缓存及真实运行容器。必要时由数据库管理员按已演练的备份恢复。

锁文件 `.platform-update.lock` 同时保存恢复标记，回退前同步为 ASCII 1，终态持久化后才改回 ASCII 0。终态写盘失败或回退中断会保持锁定，执行器不会反复切换。

状态缺失、无效或不一致时，停止自动操作并核对可信备份、部署记录和镜像身份。由授权人员在停机状态恢复一致的状态文件与锁，保留历史最高版本和连续失败事实。若两次失败已锁定，应先手工完成受信的兼容版本部署与健康验证，再按已核验的成功事实校正安装记录、版本下限和失败计数，生成全新代号并解除锁定。没有可信记录时保留人工维护。禁止删除文件重新初始化以绕过版本下限。

### 验证

在隔离目录运行 `uv run pytest tests/unit/test_maintenance.py tests/unit/test_update_boundaries.py tests/unit/test_diagnostic_boundaries.py -q` 检查清单签名、版本、网络限制、日志与执行器替身。在独立 MySQL 测试环境运行 `uv run pytest tests/integration/test_maintenance.py -q` 检查权限与审计。前端运行 `pnpm --dir web test src/features/maintenance/Maintenance.test.tsx`。生产启用前在独立项目试验并发、就绪超时和回滚，确认旧镜像与数据库兼容。
