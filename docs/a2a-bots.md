# 助手团队与 A2A

在管理台打开 **助手团队**（`/bots`）。角色、主页、任务、记忆和伙伴关系保存在平台库中。设计参考 [Orca Bots](https://orca.dev/bots) 与 [Orca 项目](https://github.com/stablyai/orca) 的主页、任务对话和待确认事项。部署无需安装 Orca，也不用同步本地文件。

## 从一份月度简报开始

1. 在 Agent 管理中配置模型并发布至少一个支持普通文本输入的版本。需要自主协作或人工提问时，请选支持工具调用的模型。按[部署指南](deployment-guide.md)启动 API、Agent Worker、控制队列 Worker、Beat 和相应中间件。控制任务负责补送已完成的协作结果。
2. 用「财务报表助手」和「总控助手」模板各建立一个角色。可修改名称、职责、行为规范、头像、颜色和 Agent 版本。另有合规、客服、研发及自定义模板。普通成员只能维护自己的团队。
3. 在总控的「设置与 A2A」勾选财务伙伴并保存。到「记忆」新增“金额统一使用人民币，按万元保留两位小数”。有效状态可切换。遗忘会删除该条事实，已经接受的运行证据和既有对话仍按原记录保留。
4. 在主页输入 `@财务报表助手 核对月度简报中的统计口径`，也可以选择伙伴及交接或提问。总控可收到独立任务的回报并汇总。另一种做法是直接要求总控“请用 bot_delegate 向财务询问统计口径，收到回报再整理结论”。
5. 新建任务对话“月度简报”，填写完成标准“确认发布范围并记录结论”。要求助手先用 `bot_decide` 单独提出决策问题。出现「待我确认」时，按快捷选项或填写回复。模型是否调用工具由实际能力与推理决定。对需要强制审批的业务，仍须在业务服务配置审批，不能仅依靠提示词。

聊天中可停止运行。已有 Agent 审批仍在原审批页处理。任务可手动开始、等待、继续、补充进展、完成或取消。取消会提交底层 Run 的取消状态，Worker 按租约停止后续工作。已发送的外部请求可能已生效。

## 数据、事务与权限

| 对象 | 契约 |
| --- | --- |
| 角色与记忆 | `bot_profile` 绑定已发布的 Profile 和精确修订。切换后下一轮建立新物理线程，旧线程历史仍可见。当前运行和暂停恢复沿用原快照。 |
| 对话与运行 | `bot_chat` 的角色与作用域联合唯一。每个角色一个主页，任务对话各自持有独立线程。`bot_turn` 记录运行、输入摘要、请求键和链路径。相同请求重试复用原运行，内容冲突拒绝。 |
| 人工确认 | `bot_item` 与 `bot_item_event` 保存当前状态和追加时间线。状态与问题随 SDK 中断原子提交。回复须匹配修订、当前运行、暂停批次和检查点。重复回复返回 409。 |
| 协作 | `bot_chain` 持有总预算，公开 UUID 是 `correlation_id`。`bot_a2a_message` 固定有向会话、调用路径、`hop_depth` 和原始请求。 |
| 远端 | `external_a2a_agent` 保存经过验证的卡片地址、同源端点及 Fernet 密文。只有管理员可登记和停用。 |

[双库启动迁移](../sql/README.md)在空库建立最新结构并记录 v1 到 v8。存量 v7 在迁移锁内补齐上述九表，核验结构后写入 `bot_fleet` 回执。两种引擎均使用 SQLAlchemy ORM 和内部父键引用守卫。SQL Server 使用二进制排序、非空过滤唯一索引及平台排他锁适配，MySQL 按平台要求配置字符集并使用锁定读取。完整脚本仅用于空库，增量文件见 [MySQL](../sql/revisions/v8/mysql.sql) 与 [SQL Server](../sql/revisions/v8/sqlserver.sql)。

管理端入口为 `/admin/platform/bots`。每次请求按当前登录身份、租户、拥有者与权限校验。助手、应用、已发布版本、记忆、远端、会话及任务各显示至多 100 条，助手和应用按最新优先，主页与待确认任务各自在所在列表中优先。任务可直接打开窗口外的关联会话。各任务独立显示最近 20 条进展。每个会话显示最近 40 轮运行和 40 条协作消息。超过窗口时接口通过相应的 `*_truncated` 标记提示，界面暂不提供历史翻页。同一助手同一修订的设置草稿在右栏切换页签后保留，远端令牌输入在离开设置时清除。后台标签页暂停轮询。遇到 401、403 或 404 时停止自动重试，请核对权限和角色后手动刷新。其余读取失败从 3 秒起指数退避，最长间隔 60 秒，读取成功后恢复正常节拍。

- 角色设置和记忆编辑提交所见修订。每个角色至多保留 100 条记忆。有效记忆以明确的起止标记分隔，按创建顺序从新到旧注入完整 JSON 记录，最多 8,192 个 UTF-8 字节。主题、正文和来源经过规范化与凭据检测。长链接的查询参数及片段也会检查疑似密钥。误判时请改写事实，禁止把秘密拆开存储。检测无法识别全部编码或伪装形式。
- 接受时把角色指令、有效事实、允许的伙伴和远端上限固定在 Run 中。禁止 Profile 级跨线程记忆混入。换版保留逻辑会话与历史，新线程不会重放旧模型的全部上下文。工具型 Agent 保留既有业务授权与审批。[Agent CLI](agent-cli.md) 沿用只读、无工具边界，可手工向伙伴派发。
- 首次发言或直接向伙伴委派时，状态从 `planned` 进入 `in_progress`，可等待、请求确认或完成。等待和待确认分别使用 `waiting`、`needs_you`，确认后恢复 `in_progress`。各非终态均可取消。`done` 和 `canceled` 为终态。确认与恢复绑定 `bot_item.run_id`，主页事项在运行终态且没有下游回报时收口，后台按 `bot_item(state, id)` 查找需要补偿的事项。取消同时关闭下游待回报链并取消关联运行，未写入或已确认停写的线程立即释放。共享 Agent 改为私有后，原运行拥有者仍可取消个人运行、改绑或归档。托管线程不接受从 Agent 页面发起的纠正、采用修订或清理。
- `bot_delegate` 依照本轮固定的伙伴 UID 名单装配。伙伴正在编辑时，SQL Server 可临时省略其名称，仍保留 UID。受信工具在派发事务内复核双方状态、归属、实时白名单和本轮授权。浏览器生成请求 UUID，工具使用可信运行及工具调用标识。服务先按主键升序锁定涉及的角色，再锁会话、任务、物理线程、Agent 配置和运行，最后锁链预留额度。引用守卫仅对拥有者取共享锁。服务复查权限、当前运行及实际伙伴白名单。一次 `handoff` 或 `question` 预扣请求和唯一 `reply` 两个名额。单链最多 4 跳、10 条消息，即最多 5 次前向委派。路径中出现过的角色不能再次向前进入。超限、环路及拒绝在业务回滚后另记审计。
- 每个目标都有独立会话。待回报时禁止手工覆盖最后一轮或重置链。控制任务等待嵌套委派结束、发起会话空闲，再把同链结果作为数据回送。SQL Server 候选扫描跳过已锁行，下一周期补查。正式投递依照同一角色锁序重验消息、角色、任务和运行。候选按租户内排名交替消费，每轮至多 120 条。永久拒绝回滚后独立记录 `bot.reply.rejected` 并结束待回报状态。短暂冲突按 5、10、20 秒退避，累计 4 次失败后关闭。归档前先发现全部活跃会话及下游，再按角色主键顺序加锁并复核。关系变化返回 409，需刷新重试。同一事务取消角色的在途运行、待确认项和未回报的下游任务，按消息主键关闭相关委派，不反向取消上游。归档涉及应用任务时还需应用管理权限，并校验服务身份。旧版归档遗留的个人运行仍允许本人取消。原消息锁和非空父键唯一约束防止重复消费。回复与唤醒运行同事务落库，提交后通知 Worker。回报文本最多 8,000 字符。停用、撤权、取消会阻止相应后续执行。

## 应用接入

实现 [A2A v0.1.0 JSON 契约](https://github.com/a2aproject/A2A/blob/v0.1.0/specification/json/a2a.json) 的单次文本任务子集。保留早期 `tasks/send`、`tasks/get`、`tasks/cancel` 和卡片 `authentication`。REST 为本平台提供的等价入口。暂不支持后续版本的 `message/send`、[现行规范](https://a2a-protocol.org/latest/specification/)的其他绑定、批请求、通知、文件、流式订阅和推送。平台内部聊天仍使用 Agent 事件流。

1. 管理员按[应用凭据说明](../src/agent_platform/modules/applications/README.md)创建应用并安全保存长期凭据。选择租户共享的已发布 Agent，启用目标角色的“对外开放 A2A”，勾选允许接入的应用后保存。默认关闭。使用独立的公开职责和提示词，避免在角色或模型配置中放敏感材料。
2. 在管理台预览或复制卡片，也可通过 `GET /admin/platform/bots/{bot_uid}/agent.json` 预览。部署时将 `AGENT_PLATFORM_PUBLIC_BASE_URL` 设置为可信公开来源，例如 `https://agents.example.com`。可包含部署路径前缀，不能包含凭据、查询或片段。未配置时卡片只返回站内相对路径，外部客户端需自行补全来源。服务不会读取请求的 Host 来拼卡片。预览本身不授予访问权。
3. 所有外部请求包括卡片发现均须携带应用 Bearer 凭据。下例用环境变量代替真实值，请在安全环境配置 `A2A_BASE`（包含角色 UUID 的完整 RPC 地址）和 `APP_CREDENTIAL`，避免在日志或终端历史中打印它们。

```sh
curl --fail --silent --show-error \
  -H "Authorization: Bearer $APP_CREDENTIAL" "$A2A_BASE/agent.json"

curl --fail --silent --show-error \
  -H "Authorization: Bearer $APP_CREDENTIAL" -H 'Content-Type: application/json' \
  "$A2A_BASE" -d '{
    "jsonrpc":"2.0","id":1,"method":"tasks/send",
    "params":{"id":"report-42","sessionId":"finance-42",
      "message":{"role":"user","parts":[{"type":"text","text":"列出月报需要核验的字段"}]}}
  }'

curl --fail --silent --show-error \
  -H "Authorization: Bearer $APP_CREDENTIAL" -H 'Content-Type: application/json' \
  "$A2A_BASE" -d '{"jsonrpc":"2.0","id":2,"method":"tasks/get","params":{"id":"report-42"}}'
```

| 相对 `/rpc-api/platform/a2a/bots/{bot_uid}` 的 HTTP 入口 | 用法 |
| --- | --- |
| `GET /agent.json` | 返回名称、职责、地址、角色修订、能力、技能、Bearer 方案和默认文本模式 |
| `POST` 到基址 | JSON-RPC 2.0。请求 `id` 用于响应匹配，`params.id` 是客户端任务编号 |
| `POST /tasks` | 正文与 `tasks/send` 的 `params` 相同 |
| `GET /tasks/{id}` | 等价于 `tasks/get`，成功结果位于 `artifacts[].parts[].text` |
| `POST /tasks/{id}/cancel` | 任务编号来自路径，无需正文。对应 JSON-RPC `tasks/cancel` 的 `params` 为 `{"id":"report-42"}`，重复取消已取消任务安全 |

例如，取消尚未完成的任务可执行以下命令。

```sh
curl --fail --silent --show-error -X POST \
  -H "Authorization: Bearer $APP_CREDENTIAL" "$A2A_BASE/tasks/report-42/cancel"
```

同租户、同应用、同角色和任务编号只接受一份输入。相同任务号异文或改用另一会话会被拒绝。为每项新工作生成新编号。即使重复使用 `sessionId`，不同任务也分别创建物理线程。单条消息支持 1 至 4 个文本部分，每部分最多 8,000 字符，仍受底层 Agent 输入口径限制。

| Run 状态 | A2A 状态 |
| --- | --- |
| `QUEUED`、`RETRY_WAIT` | `submitted` |
| `RUNNING`、`RECOVERY_PENDING` | `working` |
| `WAITING_APPROVAL` | `input-required` |
| `SUCCEEDED` | `completed` |
| `FAILED`、`TIMED_OUT` | `failed` |
| `CANCELLED` | `canceled` |

应用任务不读取个人记忆，不继承默认策略或挂载 Skill，快照移除 MCP 和内置工具，也不保存默认 Grafana MCP 地址，文件系统及角色协作关闭，无法替用户批准操作。保留 `input-required` 映射，当前外部子集不提供人工审批回复。外部任务经 `ApplicationAccessService` 验证，和策略评估共享限流桶及提交并发门。按平台默认预算，每应用每分钟 120 次、突发 20、并发 10、请求 1 MiB、结果 256 KiB、最长 120 秒。模型本身可有更短时限。

凭据缺失或无效返回 HTTP 401，权限不足 403，超限 429。读取请求正文超时返回 HTTP 408（`REQUEST_BODY_TIMEOUT`），超出应用请求预算返回 HTTP 413（`REQUEST_TOO_LARGE`）。JSON-RPC 解析、信封、方法、参数错误依次为 -32700、-32600、-32601、-32602。不可见任务为 -32001，已终结且无法取消为 -32002。JSON-RPC 请求编号为 1 至 128 个非控制字符或绝对值不超过 2⁵³−1 的整数。拒绝非标准数值。完整响应信封计入结果限额，超限及内部错误返回 -32603。A2A 路由响应设置 `Cache-Control: no-store`。全局中间件可在进入路由之前拒绝超长请求。按退避策略查询结果，遇到传输中断请用原任务编号核验状态。

## 受控远端

在管理员自己的角色设置中登记 HTTPS Agent Card URL 与远端专用 Bearer 凭据。每个角色最多登记 100 个启用的远端。启动时校验 Fernet 密钥格式。服务拒绝用户信息、查询参数、片段、跨源端点、重定向及非公网 DNS 结果。拒绝尾点主机、内网后缀、端口 0、过渡地址及混合解析结果。每次连接重新解析全部地址，缺少已验证的固定地址时停止发送，固定地址拨号，保留原 Host 和 TLS SNI，不继承环境代理。单次发现或发送最多接收 64 KiB 未压缩 JSON。`AGENT_PLATFORM_BOT_REMOTE_TIMEOUT_SECONDS` 默认 10 秒，范围大于 0 且不超过 60 秒。

`bot_remote` 仅接受已登记的目标编号与明确文本。模型生成的正文可能包含业务数据，管理员应仅为批准的数据接收方开启此能力。平台不自动附带对话、记忆或本地凭据。权限、目标和凭据解密预检通过后才预留链额度与调用回执，在 DNS 之后复验执行身份、远端状态和运行租约。只提交一次 `tasks/send`，返回任务编号、状态和可用产物。审计将远端受理、拒绝和无法确认分别记录为 `bot.remote.accepted`、`bot.remote.rejected` 和 `bot.remote.unknown`。受理与完成分开处理。发送开始后发生中断或未明确拒绝的异常，按结果未知处理。独立审计写入受 2 秒期限约束，数据库故障或超时只记录回执号告警，保留原始调用结果及预留记录。发生断线或未知结果时核对远端任务，平台不自动轮询、重发或替远端取消。

## 验证

运行 `uv run python -m tools.schema_export --check`、`uv run pytest tests/unit/test_a2a_bots.py -q` 和 `pnpm --dir web test --maxWorkers=4 src/features/bots`。按[双引擎部署](../sql/README.md)准备独立测试库与凭据，完成初始化后以 `BOT_ISOLATED_QA=1 uv run pytest tests/integration/test_a2a_bots.py -q` 验证真实数据库、SDK、应用认证、任务取消及并发竞争。集成测试会创建测试租户与运行数据，仅使用隔离环境。模型回复、远端 DNS 和网络传输采用测试替身。
