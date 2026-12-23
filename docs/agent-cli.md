# Agent CLI 快速接入

## 在管理台创建 Agent

1. 从 **工作空间 → Agent CLI 接入** 进入 `/agent-cli`。人工账号需要 `read` 和 `connections.manage`，创建草稿还需要 `edit`。服务身份不可操作。
2. 选择已安装的预设并点击 **快速接入**。确认连接与 Agent 名称、模型 ID，填写该供应商独立的 API Key（仅限不含空格的可打印 ASCII）。模型 ID 最长 96 字符。默认模型只是建议值，需与实际账号权限一致。名称不要含秘密。
3. 点击 **验证并保存**。平台用固定短消息请求模型回复 `OK`。通过后，在同一事务内加密保存租户连接并创建私有、未发布的 Agent 草稿。连接可供租户内其他获授权的 Agent 选用，私有可见性仅针对草稿。
4. 从回执打开草稿，调试后按现有权限发布。已有 Agent 可在模型连接选择器中选择 CLI 和对应模型。使用只读工作区，关闭流式、重试、工具和技能，清空采样参数与结构化输出要求。CLI 不支持平台文件工具、交互登录、OAuth、宿主机项目和个人配置。

**验证并保存、验证连接、确认更新** 都会发送模型请求，可能计费。仅查看目录、重新检测和检查更新只在当前 API 节点离线验版。Worker 调用前会在自身节点复核。不同节点可能存在部署偏差。预设目录按进程合并并发请求，缓存一份不含身份或凭据的结果，默认 10 秒。重新检测可能在期限内复用目录。检查更新、验证连接和实际调用都重新验版。目录发现与单连接检查各有一个离线名额，验证及推理使用独立的业务并发额度。目录中出现异常时仅向本轮请求返回结果，不更新缓存或延长有效期，下一次请求可立即重试。

## 部署者准备执行环境

默认清单为空，页面显示未知，现有 HTTP 模型无需改动。API 和 Agent Worker 需要在支持 cgroup v2 资源约束的 Linux 上以专用普通账号运行本地 [rootless Podman](https://docs.podman.io/en/latest/markdown/podman-run.1.html)。入口固定为 `/usr/bin/podman`。默认 Compose 未内置这个环境。不要挂载引擎套接字、用户目录或把平台改成特权容器。

1. 使用受控构建流水线从官方发行物制作单一 CLI 镜像，核对来源、版本、校验信息和依赖。审核后离线分发相同镜像到每个执行账号的本地镜像库。镜像须提供下表绝对入口以及运行依赖，支持 UID/GID 65532、只读根文件系统、空白 HOME 和非 TTY 标准输入。检查镜像与宿主 Podman 默认配置，禁止预置密钥、代理、项目、自动升级、可写主机挂载、插件和外部工具。Gemini 还须支持下述管理员策略和零工具调用统计。实际验证限制有效后再批准该版本。
2. 预置名为 `agent-cli` 的专用网络，使用部署侧防火墙或受控出口只允许对应模型服务和必要的 DNS。阻断宿主、元数据、管理网及其他租户。仅创建同名网络不会自动配置出口白名单。平台的 HTTP 域名校验不覆盖 CLI 内部发出的请求。
3. 逐节点核对本地完整镜像 ID 和实际版本。以下命令用于演示加载已审核归档，文件和标签需要换成实际交付物。不要把供应商 API Key 写入镜像、命令、部署清单或日志。

```sh
/usr/bin/podman load --input approved-codex.oci
/usr/bin/podman image inspect --format '{{.Id}}' localhost/approved-codex:0.180.0
/usr/bin/podman run --rm --pull=never --network=none --read-only --user=65532:65532 \
  --stop-timeout=0 --init --read-only-tmpfs=false --memory=1g --memory-swap=1g \
  --tmpfs=/tmp:rw,nosuid,nodev,noexec,size=128m,mode=1777 \
  --tmpfs=/home/agent:rw,nosuid,nodev,noexec,size=128m,mode=1777 --env=HOME=/home/agent --workdir=/tmp \
  --entrypoint=/usr/local/bin/codex localhost/approved-codex:0.180.0 --version
```

4. 将完整镜像 ID 的 64 位小写十六进制部分及 CLI 输出的准确版本登记到所有节点，随后重启相关进程。下例的 ID 是占位值。每种 CLI 至多登记 8 个版本。并发名额按进程计，取值 1 到 8，目录缓存 `preset_ttl_seconds` 取值 1 到 60 秒，探测时限 1 到 15 秒，推理时限 1 到 90 秒。

```dotenv
AGENT_PLATFORM_AGENT_CLI={"releases":{"codex":[{"version":"0.180.0","image_id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}]},"concurrency":3,"preset_ttl_seconds":10,"probe_seconds":6,"request_seconds":45}
```

### 适配器约定

入口均位于镜像的 `/usr/local/bin/`。所有预设先执行 `--version`，完整匹配版本和受支持的版本横幅。前四种支持接入、验证、文本推理和更新，后两种仅支持符合 SemVer 的版本探测。日期构建、其他横幅及不支持下列参数的旧版不能直接使用。

| CLI 与清单键 | 入口 | 默认模型和凭据变量 | 非交互协议 |
| --- | --- | --- | --- |
| [Claude Code](https://code.claude.com/docs/en/cli-reference) `claude` | `claude` | `sonnet` · `ANTHROPIC_API_KEY` | `-p --bare --tools "" --no-session-persistence --max-turns 1 --output-format text`，取文本 |
| [Codex](https://developers.openai.com/codex/noninteractive/) `codex` | `codex` | `gpt-5.4` · `CODEX_API_KEY` | `exec --ephemeral`，只读、关闭 shell、子代理和搜索，末尾 `-` 读输入，取标准输出 |
| [Gemini CLI](https://geminicli.com/docs/cli/headless/) `gemini` | `gemini` | `gemini-2.5-flash` · `GEMINI_API_KEY` | 非 TTY 管道输入，`--output-format json`，提取 `response` |
| [OpenCode](https://opencode.ai/docs/cli/commands/) `opencode` | `opencode` | `gpt-5.4` · `OPENAI_API_KEY` | `run --standalone --format json --title Agent`，仅 OpenAI，模型由服务端加 `openai/` 前缀。只拼接 `text` 事件，拒绝工具调用和错误 |
| Cursor CLI `cursor` | `cursor-agent` | 无 | 仅纯版本号 |
| Aider `aider` | `aider` | 无 | 纯版本号或 `aider <版本>` |

`--version` 的标准输出去掉首尾空白后必须与下列横幅完全一致。表中的 `V` 代表清单登记的 SemVer，最长 96 字符。

| CLI | 接受的横幅 |
| --- | --- |
| Claude Code | `V` 或 `V (Claude Code)` |
| Codex | `codex-cli V` |
| Gemini CLI | `V` |
| OpenCode | `V` 或 `opencode vV` |
| Cursor CLI | `V` |
| Aider | `V` 或 `aider V` |

Gemini 仅挂载包内 `adapters/agent_cli/gemini_policy` 到只读的 `/etc/gemini-cli`。宿主机上的策略目录和文件仅允许管理员写入。挂载根目录和 `policies` 子目录须具备其他用户读取及遍历权限（`o+rx`），两个策略文件须具备其他用户读取权限（`o+r`）。启用 SELinux 时，部署者还须为该目录及文件设置允许容器只读访问的标签。通过 [Gemini 系统设置](https://geminicli.com/docs/reference/configuration/) 的非匹配核心工具清单关闭内置工具，禁用 MCP 和扩展，并用 [Linux 管理员策略](https://geminicli.com/docs/reference/policy-engine/) 的通配拒绝规则禁止调用。策略文件缺失或权限位不足时拒绝启动并返回 `CLI_POLICY`。仅接受 `stats.tools.totalCalls` 明确为整数零且 `byName` 为空对象的响应，冲突统计、工具活动、缺失字段和异常格式均拒绝。该检查仅作第二道防线。仅批准已验证支持上述策略的可信镜像，不能用响应统计替代执行前的工具限制。

## 检查和更新

先在所有节点预装并批准新版，保留仍有历史快照引用的旧版。在已保存的连接上点击 **检查更新**。平台按 SemVer 比较当前绑定与最高批准版，按数字比较主次补丁和预发行数字段，忽略构建元数据。清单拒绝同优先级重复版本。预发行版也参与比较，生产环境只应登记允许使用的版本。

确认页显示当前修订和目标版本。显式点击 **确认更新** 后，服务端重新核定目标、离线验版、用原凭据测试新镜像，成功后加行锁核对租户、启用状态及预期修订，一次提交新连接修订与审计，然后复检镜像。更新作用于该租户这条连接的实际 CLI 版本。全局软件、其他连接和旧发布快照均保持原样。要迁移已发布 Agent，打开编辑页，在 **模型** 对照当前固定修订和连接最新修订。出现迁移提示后，即使没有编辑字段也可以点击 **保存草稿**，随后点击 **发布配置**。直接再次发布原修订会沿用原绑定。最后新建会话或按原流程显式升级会话。撤销清单里的旧镜像会让仍依赖它的调用失败。

| 反馈 | 后续操作 |
| --- | --- |
| 未知、已安装 | 确认清单、镜像和页面显示的路径。安装成功后需单独验证每个连接，页面刷新不会复用先前认证结果 |
| 未安装、异常 | 核查本地镜像、入口权限、版本输出、Podman、资源限制和模型出口。执行器缺失与 CLI 镜像缺失分别处理 |
| 未登录、可用、已停用 | 核对凭据和模型权限。仅明确的认证拒绝判为未登录，只有预期模型回复才确认可用。可停用失效连接再以新凭据接入，停用阻止后续调用 |
| 预检失败、版本冲突 | 预检失败不写修订，冲突时刷新后重新确认。并发跨进程时可能发生重复预检费用，旧修订不能覆盖新修订 |
| 已提交但复检失败、断流 | 查看修订和操作记录，核对节点部署后再次验证。断流不证明回滚，先刷新核实，禁止自动重放 |

## 代码入口与验证

- `api/agents/cli.py` 挂在 `/admin/riskcenter/agent-cli`。读取 `GET /presets` 及分页 `GET /connections`，接入使用 `POST /connections`。对 `/connections/{asset_id}/verify|check|upgrade|enabled` 发送 POST，带 `expected_revision`，升级还需 `target_version`，启停还需 `enabled`。升级在响应头发出前完成授权、归属、启用、修订和目标预检，失败按实际 HTTP 状态拒绝并审计。成功握手返回 `application/x-ndjson`，每行是 OpenAPI 的 `CliProgress`。失败行包含 `error_code` 和 `status`，`CLI_UPGRADE_RESULT_UNKNOWN` 或断流时先重新检测并核实。只有最终 `receipt` 能确认提交。代理需要关闭缓冲。
- `modules/agent_cli` 定义类型、版本和用例。复用 MySQL 的 Agent 连接、凭据、修订、审计和草稿，无建表变更。接入及升级在付费验证之后、写入前以短事务重新锁定账号和会话，复核有效期、撤销状态及当前权限。独立 `cli` 类型仅在 Agent 选择器显式请求 `include_cli=true` 时并入模型目录，隐藏内部镜像绑定。单条 `GET /model-connections/{id}?metadata_only=true` 可读取两种连接的标签，完整详情仅支持 HTTP 模型。已发布运行根据快照选择镜像并复核当前权限。
- `adapters/agent_cli` 的注册表按稳定 ID 装配参数与解析策略。新增实现需同步 `CliId`、注册项、版本和响应测试，运行 `pnpm --dir web api:generate`。页面的枚举和接入约束由 OpenAPI 生成。预设用 `connectable` 和可选 `model_hint` 控制接入能力与模型说明。前端入口为 `web/src/features/agent-cli/CliPage.tsx`。
- `PodmanProcess` 使用参数数组和固定完整镜像 ID，禁止拉取与 shell 拼接。探测断网。推理时仅按名称传递单项供应商凭据，正文走标准输入。镜像与专用服务账号是信任边界，需限制进程、容器检查及日志访问。使用容器 init 回收子进程，禁止隐式可写 tmpfs 和额外交换空间。仅为 `/tmp` 和临时 HOME 各分配 128 MiB 不可执行 tmpfs。需要从临时目录运行辅助程序的镜像不受支持。超时或取消时终止进程组，使用独立的 10 秒清理期限调用 [podman rm --force --time=0](https://docs.podman.io/en/latest/markdown/podman-rm.1.html)。回收后最多再等待 10 秒排空输出管道。引擎失联时仍需运维人员检查遗留容器。输入最多 512 KiB，标准输出与错误流各最多 256 KiB，管理台仅显示受控阶段和错误提示。
- `AgentWorker → ModelGateway → BudgetedCliChat` 复用现有预算和截止时间。一次 CLI 调用计一次平台模型尝试，默认输出预算为 160000 token，重试次数为 0。按每 token 估算 3 个 UTF-8 字节，进程输出硬限制仍然生效。上下文摘要超出 512 token 的预算时退回原有界归档索引，保留用户原文。供应商内部重试、多次请求、隐藏提示和计费无法逐项计量，需另设供应商额度。容器隔离和镜像策略对 CLI 内置能力仍然必要。

在仓库根目录运行 `uv run --frozen pytest tests/unit/test_agent_cli.py -q` 与 `pnpm --dir web exec vitest run src/features/agent-cli`。仅在**隔离测试库**按项目集成测试要求配置环境，再运行 `uv run --frozen pytest tests/integration/test_agent_cli.py -q`。集成测试使用真实 MySQL 和 Agent 图、模拟 CLI 进程。真实部署需另用受控测试账号在 API 与 Worker 节点分别验证镜像、出口、模型回复和升级后的新会话。
