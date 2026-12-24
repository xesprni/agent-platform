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

管理端入口为 `/admin/platform/bots`。每次请求按当前登录身份、租户、拥有者与权限校验。目录、记忆、任务按最多 100 条读取，对话和协作分别展示最近 40 条。确认任务优先显示。历史仍在数据库中，当前界面不提供更早记录翻页。

- 角色设置和记忆编辑提交所见修订。记忆按创建顺序从新到旧注入完整 JSON 记录，最多 8,192 个 UTF-8 字节。主题、正文和来源经过规范化与凭据检测。误判时请改写事实，禁止把秘密拆开存储。检测无法识别全部编码或伪装形式。
- 接受时把角色指令、有效事实、允许的伙伴和远端上限固定在 Run 中。禁止 Profile 级跨线程记忆混入。换版保留逻辑会话与历史，新线程不会重放旧模型的全部上下文。工具型 Agent 保留既有业务授权与审批。[Agent CLI](agent-cli.md) 沿用只读、无工具边界，可手工向伙伴派发。
- 状态从 `planned` 进入 `in_progress`，可等待、请求确认或完成。等待和待确认分别使用 `waiting`、`needs_you`，确认后恢复 `in_progress`。各非终态均可取消。`done` 和 `canceled` 为终态。主页已完成的事项保留为历史，不占用下一次提问。
- `bot_delegate` 仅在有可用伙伴时装配。浏览器生成请求 UUID，工具使用可信运行及工具调用标识。服务按拥有者、角色、会话和链加锁，复查权限、当前运行及实际伙伴白名单。一次 `handoff` 或 `question` 预扣请求和唯一 `reply` 两个名额。单链最多 4 跳、10 条消息，即最多 5 次前向委派。路径中出现过的角色不能再次向前进入。超限、环路及拒绝在业务回滚后另记审计。
- 每个目标都有独立会话。待回报时禁止手工覆盖最后一轮或重置链。控制任务等待嵌套委派结束、发起会话空闲，再把同链结果作为数据回送。SQL Server 候选扫描跳过已锁行，下一周期补查。正式投递先锁拥有者，再重验消息、角色、任务和运行。原消息锁和非空父键唯一约束防止重复消费。回复与唤醒运行同事务落库，提交后通知 Worker。回报文本最多 8,000 字符。停用、撤权、取消会阻止相应后续执行。

## 应用接入

实现 [A2A v0.1.0 JSON 契约](https://github.com/a2aproject/A2A/blob/v0.1.0/specification/json/a2a.json) 的单次文本任务子集。保留早期 `tasks/send`、`tasks/get`、`tasks/cancel` 和卡片 `authentication`。REST 为本平台提供的等价入口。暂不支持后续版本的 `message/send`、[现行规范](https://a2a-protocol.org/latest/specification/)的其他绑定、批请求、通知、文件、流式订阅和推送。平台内部聊天仍使用 Agent 事件流。

1. 管理员按[应用凭据说明](../src/agent_platform/modules/applications/README.md)创建应用并安全保存长期凭据。选择租户共享的已发布 Agent，启用目标角色的“对外开放 A2A”，勾选允许接入的应用后保存。默认关闭。使用独立的公开职责和提示词，避免在角色或模型配置中放敏感材料。
2. 在管理台预览或复制卡片，也可通过 `GET /admin/platform/bots/{bot_uid}/agent.json` 预览。部署代理必须校验 Host 并正确传递公开 HTTPS 来源，卡片中的 URL 取自请求基址。预览本身不授予访问权。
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
| `POST /tasks/{id}/cancel` | 等价于 `tasks/cancel`，参数为 `{"id":"report-42"}`，重复取消已取消任务安全 |

同租户、同应用、同角色和任务编号只接受一份输入。相同任务号异文或改用另一会话会被拒绝。为每项新工作生成新编号。即使重复使用 `sessionId`，不同任务也分别创建物理线程。单条消息支持 1 至 4 个文本部分，每部分最多 8,000 字符，仍受底层 Agent 输入口径限制。

| Run 状态 | A2A 状态 |
| --- | --- |
| `QUEUED`、`RETRY_WAIT` | `submitted` |
| `RUNNING`、`RECOVERY_PENDING` | `working` |
| `WAITING_APPROVAL` | `input-required` |
| `SUCCEEDED` | `completed` |
| `FAILED`、`TIMED_OUT` | `failed` |
| `CANCELLED` | `canceled` |

应用任务不读取个人记忆，不装配角色协作或内部业务工具，无法替用户批准操作。保留 `input-required` 映射，当前外部子集不提供人工审批回复。外部任务经 `ApplicationAccessService` 验证，和策略评估共享限流桶及提交并发门。按平台默认预算，每应用每分钟 120 次、突发 20、并发 10、请求 1 MiB、结果 256 KiB、最长 120 秒。模型本身可有更短时限。

凭据缺失或无效返回 HTTP 401，权限不足 403，超限 429。JSON-RPC 解析、信封、方法、参数错误依次为 -32700、-32600、-32601、-32602。不可见任务为 -32001，已终结且无法取消为 -32002。按退避策略查询结果，遇到传输中断请用原任务编号核验状态。

## 受控远端

在管理员自己的角色设置中登记 HTTPS Agent Card URL 与远端专用 Bearer 凭据。服务拒绝用户信息、查询参数、片段、跨源端点、重定向及非公网 DNS 结果。每次连接重新解析全部地址，固定地址拨号，保留原 Host 和 TLS SNI，不继承环境代理。单次发现或发送最多接收 64 KiB 未压缩 JSON。`AGENT_PLATFORM_BOT_REMOTE_TIMEOUT_SECONDS` 默认 10 秒，范围大于 0 且不超过 60 秒。

`bot_remote` 仅接受已登记的目标编号与明确文本。模型生成的正文可能包含业务数据，管理员应仅为批准的数据接收方开启此能力。平台不自动附带对话、记忆或本地凭据。出站前持久预留链额度与调用回执，在 DNS 之后复验执行身份、远端状态和运行租约。只提交一次 `tasks/send`，返回任务编号、状态和可用产物。受理与完成分开处理。发生断线或未知结果时核对远端任务，平台不自动轮询、重发或替远端取消。

## 验证

运行 `uv run python -m tools.schema_export --check`、`uv run pytest tests/unit/test_a2a_bots.py -q` 和 `pnpm --dir web test --maxWorkers=4 src/features/bots`。按[双引擎部署](../sql/README.md)准备独立测试库与凭据，完成初始化后以 `BOT_ISOLATED_QA=1 uv run pytest tests/integration/test_a2a_bots.py -q` 验证真实数据库、SDK、应用认证、任务取消及并发竞争。集成测试会创建测试租户与运行数据，仅使用隔离环境。模型回复、远端 DNS 和网络传输采用测试替身。
