# Agent CLI 接入与受控更新

## 接入、续登与切换

1. 在管理台打开 **Agent CLI 接入**（`/agent-cli`）。人工账号需要 `read` 和 `connections.manage`，新建草稿还需要 `edit`。服务身份不可操作。选择已安装的预设，点击 **快速接入**。
2. 确认连接与 Agent 名称、模型 ID 和认证方式。名称中不要填写秘密。模型 ID 最长 96 字符，建议值须与实际模型权限一致。**API Key** 仅接收该供应商独立的、不含空格的可打印 ASCII 密钥。点击 **验证并保存**。
3. 对获准的镜像也可选择 **官方账号 · 设备码**。先确认自己正在受信的独占工作环境里启动 Codex 或 Kimi Code CLI，点击 **发起登录**。只在新窗口的官方授权页输入本次设备码，密码和 MFA 仅在官网填写。切勿替别人授权、分享代码、转发链接或粘贴回调。若有人引导你操作、账号策略不允许设备码或无法核对登录来源，请取消。
4. 返回管理台，等待授权和固定短消息验证。仅当模型回复 `OK`，平台才会在同一事务内加密保存连接并创建本人私有的未发布 Agent 草稿。API Key 连接供租户内受权用户使用。官方账号仅授权本人可用，其他用户及无人值守服务不得借用该账号。
5. 官方账号连接点击 **续登或切换**，API Key 连接点击 **更换认证**，可替换密钥、重新授权或切换到当前镜像支持的认证方式。停用清除平台的当前密文。点击 **启用** 并确认后重新认证，验证成功才会启用。成功换证后，旧 Agent 快照不能读取新凭据。重新保存草稿、发布，再新建或显式升级会话。平台不会撤销已发出的请求，需要全局撤销时还应在提供方操作。
6. 从回执打开草稿，调试后按现有权限发布。已有 Agent 可在模型连接选择器中选择 CLI 和对应模型。使用只读工作区，关闭流式、重试、工具和技能，清空采样参数与结构化输出要求。推理不接收交互终端、宿主项目或个人配置。

官方账号的停用、续登、切换、启用及升级都要求原授权人操作。安全管理员可单独确认 **应急吊销**，清除当前凭据并停用连接，审计动作为 `agent_asset.cli.emergency_revoke`。吊销不转移使用权。早期已停用或被应急吊销且没有记录授权人标识的连接无法重新认领，需新建连接。

等待登录时可关闭弹窗或按 Escape 取消。轮询遇到瞬时网络故障或 5xx 会在剩余时限内退避重试，连续失败最多重试两次。超时、授权失败或撤权后会先请求回收名额，再允许重新发起。若取消请求本身断网或超时，旧名额可能保留到服务端超时。创建和保存请求不会自动重发。提交时断流先重新检测并核对修订，避免重复创建。**登录验证、验证并保存、验证连接、确认更新** 会发送模型请求，可能计费。浏览目录、重新检测与检查更新只在当前 API 节点离线验版。目录按进程合并请求，独立探测名额为并发配置与 4 的较小值。每款 CLI 单独缓存不含身份或凭据的健康结果，默认 10 秒。失败项下次重试，版本或登录审批改变时重新探测。检查更新、验证和实际调用均重新验版。不同节点的镜像可能不同。

## 官方认证边界

下表记录 2026-12-24 核对的 CLI 帮助、提供方文档与对应版本源码。版本用于识别协议，实际启用仍需逐镜像审批。不得采集个人已登录环境、共享订阅、导入现有文件或绕过工作区策略。

| 预设与依据 | 平台支持 | 官方交互与限制 |
| --- | --- | --- |
| [Codex 0.180.0](https://developers.openai.com/codex/auth/) | API Key、本人设备码 | `codex login --device-auth` 需工作区允许设备码。官方另有浏览器本地回调和系统凭据库。平台只运行[设备码流程](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/login/src/device_code_auth.rs)，显式指定文件存储。令牌交换和 PKCE 由 CLI 完成，平台不开放回调入口 |
| [Claude Code 2.1.357](https://code.claude.com/docs/en/authentication) | API Key | `claude auth login` 提供 Claude、Console、SSO 等浏览器登录选项。Linux 本地凭据可能位于 `~/.claude/.credentials.json`，macOS 可用钥匙串。按[使用限制](https://code.claude.com/docs/en/legal-and-compliance)不代管个人订阅 OAuth，不接收手工授权码 |
| [Gemini CLI 0.74.1](https://geminicli.com/docs/get-started/authentication/) | Gemini API Key | Google 登录依赖交互和本地缓存，例如 `~/.gemini/oauth_creds.json`。本版本帮助未提供可独立托管的设备码子命令。无头运行选用 API Key，平台不接收浏览器回调，也不导入 Google 或 ADC 个人凭据 |
| [OpenCode 2.5.1](https://opencode.ai/docs/providers/) | 仅 OpenAI API Key | [OpenAI 插件](https://github.com/anomalyco/opencode/blob/v2.5.1/packages/core/src/plugin/provider/openai.ts)支持浏览器与 `opencode auth login openai --method chatgpt-headless`。此版[凭据实现](https://github.com/anomalyco/opencode/blob/v2.5.1/packages/core/src/credential.ts)使用多提供方共享的 SQLite 表。整库不符合单一授权文件边界，不套用旧版 auth.json 或其他插件协议 |
| [Cursor CLI](https://cursor.com/docs/cli/reference/authentication)、[Aider](https://aider.chat/docs/config/api-keys.html) | 仅版本探测 | 未取得本机可验版本。Cursor 的可移植凭据协议未经核实，Aider 使用提供方 API Key 配置。两者都没有经审批的非交互执行和输出校验适配器 |

### 中国大陆预设

下表中的版本均用官方发行物执行过 `--version`、`--help`。横幅按去除首尾空白后的标准输出逐字匹配。接入项还用隔离的本地假服务验证了请求、回复和拒绝工具的行为。没有登录厂商账号或向真实模型发请求。支持版本是适配器允许的范围，部署清单还需单独批准具体镜像。发现更高的未适配版本会拒绝使用，不向下猜测兼容性。

| 预设与发行物 | 固定入口名 | 横幅与批准范围 | 认证及能力 |
| --- | --- | --- | --- |
| [Qwen Code](https://registry.npmjs.org/@qwen-code%2Fqwen-code/0.31.0) · `@qwen-code/qwen-code` | `qwen` | `0.30.9`、`0.31.0` | 北京百炼标准 Key，经 OpenAI 兼容协议推理和更新。建议模型 `qwen3-coder-plus` |
| [Kimi Code CLI](https://registry.npmjs.org/@moonshot-ai%2Fkimi-code/2.11.0) · `@moonshot-ai/kimi-code` | `kimi` | `2.11.0` | Moonshot 开放平台 Key，或本人大陆版设备码。可推理，更新须等下一版本复核。建议模型 `kimi-k3` |
| [腾讯 CodeBuddy Code](https://registry.npmjs.org/@tencent-ai%2Fcodebuddy-code/2.191.6) · `@tencent-ai/codebuddy-code` | `codebuddy` | `2.191.5`、`2.191.6` | 中国版独立 Key，可推理和更新。建议模型 `hy4` |
| [心流 iFlow CLI](https://registry.npmjs.org/@iflow-ai%2Fiflow-cli/0.5.19) · `@iflow-ai/iflow-cli` | `iflow` | `0.5.19` | 官方聚合服务已关闭，仅离线验版 |
| [TRAE CLI](https://trae.cn/trae-cli/install.sh) · [官方公开稳定版清单](https://lf-cdn.trae.com.cn/obj/trae-com-cn/trae-cli/v2/public/stable/latest.json) | `traecli` | 第一行 `traecli 0.225.0`，第二行 `installation: public` | 尚未核实全局禁工具与禁 MCP，仅离线验版 |

#### Qwen Code

- [百炼北京地域示例](https://help.aliyun.com/zh/ack/ack-managed-and-ack-dedicated/use-cases/quickly-build-a-question-and-answer-agent-using-kagent)对应 `OPENAI_API_KEY` 和固定 `OPENAI_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1`。只允许该域名的 HTTPS 出口。不要混用 Token Plan、海外凭据或任意兼容代理。
- [旧 OAuth 免费层](https://qwenlm.github.io/qwen-code-docs/en/users/qwen-serve-sessions/)已于 2026-04-15 下线。[订阅认证](https://qwenlm.github.io/qwen-code-docs/en/users/configuration/auth/)仍有 Plus/Pro 和[设备授权实现](https://github.com/QwenLM/qwen-code/blob/v0.31.0/packages/core/src/qwen/subscription-oauth-client.ts)。实测 `qwen auth --help` 标为 removed。交互式 `/auth` 和长驻服务的工作区授权流程都不符合平台一次性无头子进程、独立单文件凭据的接入方式。平台不启用该登录，不导入缓存。
- [无头模式](https://qwenlm.github.io/qwen-code-docs/en/users/features/headless/)使用标准输入，`-p` 已标弃用。固定 `--auth-type openai --approval-mode default --disabled-slash-commands LIST --allowed-mcp-server-names Disabled --output-format json --max-session-turns 1 --model MODEL --core-tools NoTools`。镜像不得注册 MCP、扩展、钩子或任何同名服务。`QWEN_CODE_SYSTEM_SETTINGS_PATH=/etc/agent-qwen/settings.json` 指向只读系统策略，排除 MCP，关闭自动记忆与技能生成，通过工具排除和权限拒绝补齐核心清单外的工具。仅用 safe mode 仍可读文件，仅限制 core 仍能出现工具搜索和技能，曾实测自动记忆发起额外请求。
- 传入两版实测的 46 个斜杠命令名，要求 `slash_commands=[]`。即使关闭工具，两个版本仍会列出 6 个内置 Agent 描述，`agents` 只接受空数组或[精确内置目录](../src/agent_platform/adapters/agent_cli/china_protocols.py)，顺序改变、新增或替换均拒绝。仅收三个事件的数组，依次为 `system.init`（版本一致、`tools=[]`、`mcp_servers=[]`）、单个纯文本 `assistant`、`result.success`。终态要求 `completed`、单轮、无拒绝、正文一致，模型主请求一次，`stats.tools` 的调用、成功、失败、耗时和各决策均为整数零，`byName={}`，技能和文件变更为零。见[脱敏样例](../tests/fixtures/agent_cli/qwen.json)。

#### Kimi Code CLI

- [PyPI kimi-cli 1.52.0](https://pypi.org/project/kimi-cli/1.52.0/) 是旧版，仅核对发布元数据。只允许表中 npm 版本。隔离对照发现 2.10.2 会把 `--stdin` 本身作为提示词，假服务返回 OK 也无法证明消息送达，已撤出支持。旧节点和绑定须迁移至已核验版本，不改用命令行透传正文。[命令参考](https://moonshotai.github.io/kimi-code/zh/reference/kimi-command.html)的 `-p/--prompt` 可与 `--stdin` 合用。平台使用 `--prompt --stdin --output-format stream-json --agent-file /etc/agent-kimi/answer.md`。固定 [Agent 文件](https://moonshotai.github.io/kimi-code/zh/customization/agents.html) 显式配置 `tools: []`，对内置、外部及 MCP 工具应用[空允许清单](https://github.com/MoonshotAI/kimi-code/blob/5ee2c92e37516b7cb4dbc3315d1e6de9959caee2/packages/agent-core-v2/src/agent/toolPolicy/toolPolicyService.ts)。不加载任何 MCP 配置。
- [开放平台](https://github.com/MoonshotAI/kimi-code/blob/5ee2c92e37516b7cb4dbc3315d1e6de9959caee2/packages/account/src/open-platform.ts)用 `KIMI_MODEL_API_KEY`、`KIMI_MODEL_NAME`、固定 `KIMI_MODEL_BASE_URL=https://api.moonshot.cn/v1`。仅允许 HTTPS 到 `api.moonshot.cn`。[Kimi Code 会员 Key](https://www.kimi.com/code/docs/) 的权益和端点不同，不能填在此处。设备码仅适用于已获准本人使用官方 CLI 的编程任务，遵守[社区规范](https://www.kimi.com/code/docs/en/kimi-code/community-guidelines.html)，禁止转售、共享、伪装客户端或替代面向团队的开放平台服务。无法限制用途的部署只启用开放平台。
- 设备码运行 [kimi login](https://github.com/MoonshotAI/kimi-code/blob/5ee2c92e37516b7cb4dbc3315d1e6de9959caee2/apps/kimi-code/src/cli/sub/login-flow.ts) 的 `--region mainland-cn` 模式。只允许 HTTPS 到 [auth.kimi.com](https://github.com/MoonshotAI/kimi-code/blob/5ee2c92e37516b7cb4dbc3315d1e6de9959caee2/packages/account/src/oauth.ts)（设备授权与轮询）和 [api.kimi.com](https://github.com/MoonshotAI/kimi-code/blob/5ee2c92e37516b7cb4dbc3315d1e6de9959caee2/packages/account/src/region.ts)（`/coding/v1` 模型与账号接口）。镜像禁止提供浏览器或 URL 打开器，检测到 `xdg-open` 时拒绝启动。容器只解析官方 stderr 固定提示。完整授权链接只允许固定路径和唯一的 `?user_code=XXXX-XXXX`，码须与下一行的两组四位大写字母或数字完全一致。浏览器只打开无参数的 `https://www.kimi.com/code/authorize_device`，在官网手动输入。拒绝其他区域、重定向参数和工作区登录。需见到本人登录成功行，退出码 0 本身不足以判定成功。
- 只取本次 [credentials/kimi-code.json](https://github.com/MoonshotAI/kimi-code/blob/5ee2c92e37516b7cb4dbc3315d1e6de9959caee2/packages/account/src/storage.ts) 的 `access_token`、`refresh_token`、`expires_at`、`expires_in`、`scope`、`token_type`，额外或重复字段拒绝。仅在临时 `KIMI_CODE_HOME` 恢复该文件和固定的 `device.toml` 配置。设备码绑定仅允许 `kimi-k3`（`--model kimi-code/k3`，订阅请求模型 `k3`）。其他模型的 Key 连接不提供设备码切换。不同区域、账号模型差异和未兼容的响应会使验证失败。
- 固定订阅配置保留 `always_thinking` 能力，默认推理强度从 `max` 调低到 `low`。隔离假服务分别返回纯文本与带 `reasoning_content` 的合成流，2.11.0 两种强度下只见三行文本协议。真实订阅模型可能不同，仍拒绝额外思考事件。
- [实测 JSONL](../tests/fixtures/agent_cli/kimi.json) 恰为 `meta/system.version`、`assistant` 纯文本、`meta/session.resume_hint` 三行，校验版本和恢复命令格式，不执行恢复命令。被拒绝的 Read 仍可能在重试后输出文本并正常退出，出现工具、额外消息、非文本、截断等一律拒绝。

#### 腾讯 CodeBuddy Code

- 依据[身份与访问管理](https://www.codebuddy.cn/docs/cli/iam)及发行包的 `product.internal.json`，只传 `CODEBUDDY_API_KEY` 和 `CODEBUDDY_INTERNET_ENVIRONMENT=internal`，HTTPS 出口只允许 `copilot.tencent.com`。不注入更高优先级的 `CODEBUDDY_AUTH_TOKEN`，不导入交互缓存、企业登录或私有域名。未核实可独立托管的账号设备码流程。
- [无头模式](https://www.codebuddy.cn/docs/cli/headless)支持 `-p/--print`。实测 `--output-format json` 返回含输入与内部信息的消息数组。为核验完整轮次，使用 `-p --verbose --output-format stream-json --model MODEL --tools "" --disallowedTools LIST --strict-mcp-config --mcp-config '{"mcpServers":{}}' --max-turns 1 --no-session-persistence`。[参数说明](https://www.codebuddy.cn/docs/cli/cli-reference)中空工具串关闭全部内置工具，另将实测目录的每个名称显式列入拒绝清单。严格模式只读空 MCP 配置。
- `init.tools` 实测仍列内置目录，须逐项匹配上述清单。`slash_commands` 在两版均列出 81 个内置命令，只允许空数组或与[固定目录](../src/agent_platform/adapters/agent_cli/china_protocols.py)完全一致。要求 `modelUsage` 的键集合恰为初始化模型。假服务收到的工具列表为空。仅接受[六行样例](../tests/fixtures/agent_cli/codebuddy.json)的 init、status、usage_update、assistant、usage_update、result。要求 MCP 和拒绝记录为空、服务端工具为空、单一主模型调用、单一阶段、终态 stop、成功正文与唯一文本一致。实测 `num_turns=2` 计输入和回答。被拒工具后的额外轮次即使最终成功也不采信。

用 OpenAI 兼容假服务分别模拟 `finish_reason=stop`、`end_turn`、`length`。正常样本中 Qwen 和 CodeBuddy 的 `message.stop_reason` 均为 JSON null，仍逐项校验终态。Qwen 会将 `end_turn` 归一为 completed，CodeBuddy 对应终态未通过校验。截断曾触发 CLI 内部续写，多轮结果全部拒绝，不能据此保证厂商仅计费一次。没有依据接受额外的 `message.stop_reason` 字符串。

#### 仅探测的大陆预设

- [心流 iFlow](https://github.com/iflow-ai/iflow-cli) 的[停维公告](https://vibex.iflow.cn/t/topic/4819)及[停服公告](https://vibex.iflow.cn/t/topic/5753)确认 2026-04-17 关闭托管模型与搜索。此前的 Qwen、DeepSeek、Kimi、GLM 等聚合能力不能再据此承诺。旧[配置文档](https://docs.iflow.cn/cli/configuration/settings/)有心流认证和自定义 OpenAI 兼容服务的 `IFLOW_API_KEY`、`IFLOW_BASE_URL`、`IFLOW_MODEL_NAME`。实测支持 `-p/--prompt`、`--output-file`、`--allowed-mcp-server-names` 和 `--max-turns`，`--output-format json` 报未知参数。未确证禁用全部工具及事后零调用证据，不接账号、密钥或自定义模型。
- [TRAE CLI](https://docs.trae.cn/cli_get-started-with-trae-cli?lang=zh) 的公开安装入口为 `traecli`，不要使用 IDE 的 `trae` 启动器或[同名 npm HTTP 库](https://registry.npmjs.org/trae/1.4.2)。[命令参数](https://docs.trae.cn/cli_command-line-parameters)及实测帮助有 `exec --json`（JSONL）和按名称禁用工具。未登录时 exec 返回认证要求，未核实完整终态和全局禁工具、禁 MCP 组合。登录帮助列个人、企业 SSO、App 登录与企业 PAT（`TRAECLI_PERSONAL_ACCESS_TOKEN` 或 stdin），没有可批准的设备码路径。平台不接收这些凭据。

### 设备码部署与凭据生命周期

- 仅在提供方条款、组织授权及镜像审核都允许本人远程使用官方 CLI 时开启。默认 `device_images={}`。在下节 `releases` 之外，将同一完整镜像 ID 单独登记到 `device_images.codex` 或 `device_images.kimi`，每款最多 8 项。共用镜像时须按 CLI 分别审批。历史扁平数组仅在每个 ID 唯一归属一种支持设备码的 CLI 时自动分组，归属不明、重复审批或未登记的镜像均阻止启动。还需本地 crun、支持 `--preserve-fd` 的 Podman 与镜像内的 `/usr/bin/python3`（3.11+）。禁用进程转储及敏感流量记录。缺少条件时保留 API Key 模式。
- 在受控出口按提供方和模式分别允许必要的 HTTPS 目的地。Codex 登录使用 `auth.openai.com`，ChatGPT 请求使用 `chatgpt.com`，OpenAI API Key 使用 `api.openai.com`，Claude API 使用 `api.anthropic.com`，Gemini 使用 `generativelanguage.googleapis.com`。部署时按已审核版本验证实际域名和 DNS。浏览器在容器外完成官网认证。不要开放任意重定向、宿主回环、整个公网或本地代理。
- Codex 只展示匹配官方固定提示的 `https://auth.openai.com/codex/device` 与用户码。拒绝额外 URL、参数、片段、非标准端口与伪装域。CLI 在新容器中以 `-c 'cli_auth_credentials_store="file"'` 登录，读取独占 `CODEX_HOME` 内本次生成的 [auth.json](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/login/src/auth/storage.rs)。固定目录描述符、0700 目录、0600 单链接普通文件、24 KiB 上限和[字段白名单](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/login/src/token_data.rs)共同约束读取。写入时还会检查最终 Fernet 密文不超过 65535 字节，超出上限会拒绝保存。私有套接字与进程标准流分离。关闭 CLI 继承，只在容器内解析提示，丢弃原始诊断。
- 两款均以固定目录描述符和 `O_NOFOLLOW` 打开独立文件，`fstat` 校验所有者、权限、链接数和大小，读取后复核路径、inode 和变化时间。通过内核匿名 `socketpair()` 和 `--preserve-fd` 传送挑战码与限长凭据，宿主不落地明文，不传入命令行、环境或日志。文件最多 24 KiB，最终 Fernet 密文最多 65,535 字节。前后端共享 OpenAPI 的两个精确 HTTPS URL 和用户码正则，构建时按 CLI 生成固定映射，预设、轮询及渲染均须与该映射精确一致，禁止串用两个合法地址。仅本人会话可轮询和提交，主动撤权后取消任务，写入时通过 `lock_current_actor()` 复核。管理员的应急吊销请求须显式携带 `emergency_revoke=true` 且 `enabled=false`。
- 平台用 Fernet 封装租户、连接、凭据代数和官方账号授权人。仅在验证、推理、升级预检的独立临时 HOME 中还原本次凭据。容器销毁后不回写任何自动刷新结果，避免并发刷新覆盖停用或换证。提供方若轮换刷新令牌，原值可能提前失效，此时需手动续登。升级仅变更镜像修订，不替换认证。
- 登录会话只保留在原 API 进程中。部署单进程或将同一租户的登录请求稳定路由至同一进程，以落实租户上限。进程重启后需重新发起。默认 `login_seconds=480`（300–600 秒。Codex 官方提示 15 分钟，Kimi 以官方挑战的剩余时间为准，任一侧先到期即失效）、`login_slots=4`（1–16）、`tenant_login_slots=2`（1–4）、`login_failure_seconds=10`（3–30 秒，仅保留失败状态）。登录探测、授权和首次模型验证使用独立登录名额，分阶段释放，不占普通推理名额。并发额度按进程计，集群统一上限还需网关限流。
- 登出、吊销和账号撤权在数据库提交成功后，按租户、操作者和会话主动回收本进程内的对应登录。账号级撤权会回收该操作者全部登录。多进程部署也需将登出和账号管理请求路由到同一进程。其他进程不会收到内存通知，仍由下次请求的会话复核、写入前复核和登录到期回收保障。
- 在 `/admin/platform/agent-cli` 下用 `POST /logins` 发起，提供 `create` 或已有的 `connection_id` 和 `expected_revision`。原租户、操作者和会话通过 `GET /logins/{login_id}` 轮询，授权后继续轮询才会验证。可用 `DELETE /logins/{login_id}` 取消。验证就绪后 `POST /logins/{login_id}/finish` 一次性消费结果。替换密钥使用 `POST /connections/{asset_id}/api-key`。写事务内重新锁定会话，复核权限和修订。管理台按 `auth_modes`、`login_hint` 和 `device_available` 展示选项。

**旧凭据迁移**  新密文绑定 CLI、租户、连接、认证方式和凭据代数。缺少 CLI 标识或归属不符的历史记录一律返回 `CLI_AUTH`（409）。升级前请盘点并安排重新认证。API Key 可通过更换认证重新验证。旧设备码连接先由管理员应急吊销，再由可确认的原授权人重新登录，无法确认原授权人时须新建连接。重新保存并发布依赖配置，显式升级历史会话。设备码新建、换证及升级提交前再次核对登录能力、支持版本、绑定模型和双重审批，更新既有连接时在行锁内复核。

## 部署者准备执行环境

默认清单为空，页面显示未知，现有 HTTP 模型无需改动。API 和 Agent Worker 需要在支持 cgroup v2 资源约束的 Linux 上以专用普通账号运行本地 [rootless Podman](https://docs.podman.io/en/latest/markdown/podman-run.1.html)。入口固定为 `/usr/bin/podman`。默认 Compose 未内置这个环境。不要挂载引擎套接字、用户目录或把平台改成特权容器。

1. 使用受控构建流水线从官方发行物制作单一 CLI 镜像，核对来源、版本、校验信息和依赖。审核后离线分发相同镜像到每个执行账号的本地镜像库。镜像须提供下表绝对入口以及运行依赖，支持 UID/GID 65532、只读根文件系统、空白 HOME 和非 TTY 标准输入。检查镜像与宿主 Podman 默认配置，禁止预置密钥、代理、项目、自动升级、可写主机挂载、插件和外部工具。镜像内须为 UID 65532 提供有效的 passwd 记录，CodeBuddy 缺少该记录会在启动时报错。禁止加载预置 MCP、预置登录配置、环境凭据和用户插件。实际验证限制有效后再批准该版本。运行参数使用 `--http-proxy=false`、具名 `--unsetenv` 和 `--unsetenv-all` 清除默认代理、备用认证与端点，再用 `--env` 显式提供固定路径和该适配器所需变量。参考 [Podman 5.6.2 合并顺序](https://github.com/containers/podman/blob/v5.6.2/pkg/specgen/generate/container.go#L206-L228)，部署前用合成环境确认所用版本会保留显式值，镜像不得依赖继承的环境配置。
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
AGENT_PLATFORM_AGENT_CLI={"releases":{"codex":[{"version":"0.180.0","image_id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}]},"device_images":{"codex":["aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"]},"concurrency":3,"preset_ttl_seconds":10,"probe_seconds":6,"request_seconds":45}
```

### 大陆镜像审批清单

1. 对照[固定版本和横幅](#中国大陆预设)，核验官方发布包及完整性、依赖和版本输出。逐个节点校验镜像 ID，禁止用标签确认。iFlow 和 TRAE 无需联网或配置任何凭据。其余三款只放行上文按认证方式列出的 HTTPS 目的地，阻止任意重定向和代理。未完成设备码单独审批时保持 `device_images` 为空。
2. 校验 wheel 和部署镜像的 `adapters/agent_cli` 内含 `qwen_policy/settings.json`、`kimi_policy/answer.md`、`kimi_policy/device.toml`。只读挂载目标分别为 `/etc/agent-qwen`、`/etc/agent-kimi`。与 Gemini 的 `settings.json` 和 `policies/deny.toml` 一样，安装时建议 `umask 022`，对上述三个策略树执行 `chmod -R a+rX,go-w`。目录须 `o+rx`、普通文件须 `o+r`，禁止组或其他用户写入。只允许管理员维护策略及其祖先目录，部署介质只读，防止检查后至 Podman 挂载之间的路径替换。禁止路径含逗号或软链。通过目录 FD 和 `O_NOFOLLOW` 逐级打开，同一文件 FD 上用 `fstat` 检查类型、权限和大小并核对已审 SHA-256，复核路径指向的 inode 与变化时间，每文件最多 16 KiB，缺失、篡改或不可读返回 `CLI_POLICY`。修改静态策略时须复验实际工具行为再更新摘要。启用 SELinux 时检查只读标签与实际 UID 的访问权限。
3. 用隔离假服务核验空工具请求和工具诱导拒绝，再用已获准的测试账号验证出口、权限与模型可用性。Agent 将消息、助手回复、摘要和跨会话记忆统一投影为单行 RFC 8259 JSON，从 `{` 起始。邮箱、代码中的 `@` 以 `\u0040` 无损传输，换行符也转义，解析 JSON 可还原原文。四款真实 CLI 和本地假端点已验证传输，未验证真实模型如何理解转义。为避免 Qwen、Kimi、CodeBuddy 和 Gemini 在工具策略前[展开文件或命令](https://github.com/QwenLM/qwen-code/blob/v0.31.0/packages/cli/src/nonInteractiveCli.ts)，底层原始输入含字面 `@` 或任意一行去除前导空白后以 `/`、`!` 开头均返回 `CLI_INPUT`，外观看似 JSON 也不会豁免。缺字段、工具事件、未知事件、异常格式或无法证实安全的回复会失败，不能降级为直接转发 stdout。仅批准能返回受支持纯文本结构的模型与版本。

### 适配器约定

入口均位于镜像的 `/usr/local/bin/`。所有预设先执行 `--version`，完整匹配版本和受支持的版本横幅。国际预设见下表，其中前四种支持接入、验证、文本推理和更新，后两种仅支持版本探测。大陆预设和横幅见上文[中国大陆预设](#中国大陆预设)。日期构建、其他横幅及不支持下列参数的旧版不能直接使用。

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

Gemini 0.74.1 在未信任工作目录的无头模式可能退出 55。仅对本次隔离的空白临时目录设置 `GEMINI_CLI_TRUST_WORKSPACE=true`，禁止挂入实际项目。确认容器内系统策略由 root 持有，否则 CLI 可能拒绝加载。Gemini 仅挂载包内 `adapters/agent_cli/gemini_policy` 到只读的 `/etc/gemini-cli`。宿主机上的策略目录和文件仅允许管理员写入。挂载根目录和 `policies` 子目录须具备其他用户读取及遍历权限（`o+rx`），两个策略文件须具备其他用户读取权限（`o+r`）。启用 SELinux 时，部署者还须为该目录及文件设置允许容器只读访问的标签。通过 [Gemini 系统设置](https://geminicli.com/docs/reference/configuration/) 的非匹配核心工具清单关闭内置工具，禁用 MCP 和扩展，并用 [Linux 管理员策略](https://geminicli.com/docs/reference/policy-engine/) 的通配拒绝规则禁止调用。策略文件缺失或权限位不足时拒绝启动并返回 `CLI_POLICY`。仅接受 `stats.tools.totalCalls` 明确为整数零且 `byName` 为空对象的响应，冲突统计、工具活动、缺失字段和异常格式均拒绝。该检查仅作第二道防线。仅批准已验证支持上述策略的可信镜像，不能用响应统计替代执行前的工具限制。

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

- `api/agents/cli.py` 挂在 `/admin/platform/agent-cli`。读取 `GET /presets` 及分页 `GET /connections`，接入使用 `POST /connections`。对 `/connections/{asset_id}/verify|check|upgrade|enabled` 发送 POST，带 `expected_revision`，升级还需 `target_version`，启停还需 `enabled`。升级在响应头发出前完成授权、归属、启用、修订和目标预检，失败按实际 HTTP 状态拒绝并审计。成功握手返回 `application/x-ndjson`，每行是 OpenAPI 的 `CliProgress`。失败行包含 `error_code` 和 `status`，`CLI_UPGRADE_RESULT_UNKNOWN` 或断流时先重新检测并核实。只有最终 `receipt` 能确认提交。代理需要关闭缓冲。
- `modules/agent_cli` 定义类型、版本和用例。复用选定应用库中的 Agent 连接、凭据、修订、审计和草稿，无建表变更。接入及升级在付费验证之后、写入前以短事务重新锁定账号和会话，复核有效期、撤销状态及当前权限。独立 `cli` 类型仅在 Agent 选择器显式请求 `include_cli=true` 时并入模型目录，隐藏内部镜像绑定。单条 `GET /model-connections/{id}?metadata_only=true` 可读取两种连接的标签，完整详情仅支持 HTTP 模型。已发布运行根据快照选择镜像并复核当前权限。
- `adapters/agent_cli` 的注册表按稳定 ID 装配参数与解析策略。新增实现需同步 `CliId`、注册项、版本和响应测试，运行 `pnpm --dir web api:generate`。页面的枚举和接入约束由 OpenAPI 生成。预设由 `region`、`supported_versions` 展示地区与版本，`connectable`、`auth_modes`、`device_available`、`device_model`、`verification_url`、`login_hint` 和 `model_hint` 表达接入、认证及模型限制。前端入口为 `web/src/features/agent-cli/CliPage.tsx`。
- `PodmanProcess` 使用参数数组和固定完整镜像 ID，禁止拉取与 shell 拼接。探测断网。API Key 推理时仅按名称传递单项供应商凭据，正文走标准输入。镜像与专用服务账号是信任边界，需限制进程、容器检查及日志访问。使用容器 init 回收子进程，禁止隐式可写 tmpfs 和额外交换空间。仅为 `/tmp` 和临时 HOME 各分配 128 MiB 不可执行 tmpfs。需要从临时目录运行辅助程序的镜像不受支持。超时或取消时终止进程组，使用独立的 10 秒清理期限调用 [podman rm --force --time=0](https://docs.podman.io/en/latest/markdown/podman-rm.1.html)。同时等待主进程退出并排空输出管道，限时 10 秒。清理命令超时后强制终止并最多再等待 10 秒回收该子进程。引擎失联时仍需运维人员检查遗留容器。输入最多 512 KiB，标准输出与错误流各最多 256 KiB，管理台仅显示受控阶段和错误提示。
- `AgentWorker → ModelGateway → BudgetedCliChat` 复用现有预算和截止时间。一次 CLI 调用计一次平台模型尝试，默认输出预算为 160000 token，重试次数为 0。按每 token 估算 3 个 UTF-8 字节，进程输出硬限制仍然生效。上下文摘要超出 512 token 的预算时退回原有界归档索引，保留用户原文。供应商内部重试、多次请求、隐藏提示和计费无法逐项计量，需另设供应商额度。容器隔离和镜像策略对 CLI 内置能力仍然必要。

在仓库根目录运行 `uv run --frozen pytest tests/unit/test_agent_cli.py tests/unit/test_cli_device.py tests/unit/test_china_cli.py -q` 与 `pnpm --dir web exec vitest run src/features/agent-cli`。仅在**隔离测试库**按项目集成测试要求配置环境，再运行 `uv run --frozen pytest tests/integration/test_agent_cli.py -q`。集成测试使用真实应用库和 Agent 图、模拟 CLI 进程。真实部署需另用受控测试账号在 API 与 Worker 节点分别验证镜像、出口、模型回复和升级后的新会话。
