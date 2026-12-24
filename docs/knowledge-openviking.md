# OpenViking 知识库

管理台入口为 `/knowledge`。管理员可新建库，上传本地纯文本和 Markdown，浏览目录，按问题检索，按文件名查找，并逐层预览。Agent 只能读取显式绑定的库。未配置时页面给出指引，断连或身份不符时停止内容操作，不回落到旧版问答。

## 版本与服务部署

本次核对了 [PyPI 0.5.10](https://pypi.org/project/openviking/0.5.10/)、[官方 v0.5.10 发布](https://github.com/volcengine/OpenViking/releases/tag/v0.5.10)、[上游 Compose](https://github.com/volcengine/OpenViking/blob/v0.5.10/docker-compose.yml) 和 [容器入口](https://github.com/volcengine/OpenViking/blob/v0.5.10/deploy/docker/openviking-entrypoint.sh)。[平台单机模板](../deploy/compose.openviking.yml) 固定 GHCR 镜像 `ghcr.io/volcengine/openviking:v0.5.10` 及清单摘要。镜像入口在容器内运行 `openviking-server --host 0.0.0.0 --port 1933`。宿主仅发布在回环地址。平台继续使用现有 httpx，无需在平台安装 OpenViking SDK。

1. 准备支持 `configs.content` 的 Docker Compose，本次实测 v5.5.1。在仓库外创建仅部署账号可读的环境文件，例如 `/secure/openviking.env`。下面仅列字段和示意值。Compose 对 OV_ROOT_KEY、OV_EMBEDDING_KEY 和 OV_VLM_KEY 逐一校验，缺项或空值会使配置解析失败。重启策略为 `unless-stopped`。务必将三项占位凭据换成各自独立的有效值，匹配模型名、服务地址与实际向量维度。模型服务需兼容 OpenAI Embeddings 与 Chat Completions。先确认允许将文档与查询发往相应服务。
2. 从仓库根目录执行下面命令。配置挂载在 `/etc/openviking/ov.conf`，由容器在启动时解析环境变量。数据位于命名卷 `workspace` 中的 `/app/.openviking/data`。不同实例、认证模式和测试环境应使用不同项目名、卷及端口。限制 Docker 管理权限，含真实凭据时只用 `config --quiet`，避免输出环境变量、管理接口响应及请求头。
3. 等待容器健康，再按下节配置平台 API 和运行 Agent 的 Worker 进程并重启。平台在其他容器或主机运行时，回环指向各自实例，应通过受限 HTTPS 服务源访问。禁止向公网暴露数据端口。对模型地址、出站网络和 DNS 设置访问控制。切换向量模型或维度前先备份并在隔离卷验证重建。

```dotenv
OV_PORT=1933
OV_AUTH_MODE=api_key
OV_ROOT_KEY=<独立的服务管理密钥>
OV_EMBEDDING_BASE=https://api.openai.com/v1
OV_EMBEDDING_MODEL=text-embedding-3-small
OV_EMBEDDING_DIMENSION=1536
OV_EMBEDDING_KEY=<向量模型凭据>
OV_VLM_BASE=https://api.openai.com/v1
OV_VLM_MODEL=gpt-4o-mini
OV_VLM_KEY=<语义模型凭据>
```

```sh
docker compose -p knowledge --env-file /secure/openviking.env -f deploy/compose.openviking.yml config --quiet
docker compose -p knowledge --env-file /secure/openviking.env -f deploy/compose.openviking.yml up -d
docker compose -p knowledge --env-file /secure/openviking.env -f deploy/compose.openviking.yml ps
curl -fsS http://127.0.0.1:1933/ready
```

## 身份与配置

[平台环境示例](../env.example) 中的字段均以 `AGENT_PLATFORM_OPENVIKING_` 开头。只从服务端受控配置注入秘密，严禁放入浏览器、Agent 配置、调试日志和命令历史。以下变量名省略公共前缀。

| 字段 | 约束 |
| --- | --- |
| URL | 服务源，例如本机 `http://127.0.0.1:1933`。仅 localhost、127.0.0.1、[::1] 可用 HTTP，其他主机须用 HTTPS。禁止内嵌认证、路径、查询串及片段 |
| AUTH_MODE | 默认 `api_key`，另一种为 `trusted`，须与服务端一致 |
| API_KEY | 仅直连单租户使用，填写默认租户的 platform 用户密钥 |
| TRUSTED_KEY | 仅受信模式使用，填写隔离受信实例的服务凭据，绝不读取 API_KEY |
| TENANT_KEYS | 直连多租户使用 JSON 对象，从原始 tenant_id 精确映射到各自的用户密钥。禁止与单密钥同配，未登记租户不可用 |
| TIMEOUT_SECONDS | 单次操作的总时限，含身份探测和处理等待。默认 30 秒，可设 1 至 120 秒 |
| MAX_CONNECTIONS | 每进程、每事件循环复用一个 AsyncClient，连接及保持活动连接上限均默认 24，可设 2 至 64，退出时关闭 |
| WRITE_CONCURRENCY | 建库、上传和递归删除共用的并发限额，默认 6，可设 1 至 63，实际至多为连接上限减一。排队计入总时限 |
| IDENTITY_TTL_SECONDS | 已成功身份核验的有效期，默认 5 秒，可设 0 至 10 秒，0 禁用缓存 |
| RESPONSE_BYTES | 每个响应流的硬上限，默认 2097152 字节，范围 1024 到 8388608。禁止压缩、自动重定向和环境代理 |

未填服务或当前租户密钥时保留配置引导。启动时检查模式互斥，禁止 trusted 配置任一直连密钥，禁止 api_key 配置受信凭据或同时配置单密钥与租户映射。所有非空凭据及映射值须为 8 到 2048 个非空白可打印 ASCII 字符。原先将受信凭据放在 API_KEY 的环境须改用 AGENT_PLATFORM_OPENVIKING_TRUSTED_KEY 并清空 API_KEY。非回环目标先拒绝元数据别名和保留地址，首次拨号前校验全部解析地址并固定 IP，保留 Host 和 TLS SNI。服务换址后重启进程重建连接池。

账号名为小写 `t` 加原始 tenant_id 的 UTF-8 字节 SHA-256 小写十六进制前 32 位。可在平台项目下核对无密钥的示例计算。

```sh
uv run python -c 'from agent_platform.modules.knowledge.resources import account_for; print(account_for("示例租户"))'
```

### api_key 直连

* 用独立管理通道和 Root Key 调用 `POST /api/v1/admin/accounts`，请求体示意为 `{"account_id":"<计算出的账号名>","admin_user_id":"provisioner"}`。安全接收返回的 `result.user_key`。这一步产生的密钥属于账号管理员。
* 用该管理员凭据调用 `POST /api/v1/admin/accounts/{account_id}/users`，提交 `{"user_id":"platform","role":"user"}`。将此处的 `result.user_key` 单独交给平台的密钥管理系统。已存在的账号应核对用户归属，勿重复注册。平台无需管理凭据。
* 只有 `bootstrap_tenant_id` 可使用单一 API_KEY。多租户设置 TENANT_KEYS，例如 `{"east":"<东区用户密钥>","west":"<西区用户密钥>"}`。每租户使用不同账号。请求仅用 `Authorization: Bearer <用户密钥>` 认证，绝不发送 Account、User 头。
* [鉴权说明](https://docs.openviking.ai/zh/operate/security/authentication) 对直连身份头有严格限制，[接口总览](https://docs.openviking.ai/zh/reference/api/overview) 与 [锁定版本插件](https://github.com/volcengine/OpenViking/blob/v0.5.10/openviking/server/auth/plugins/api_key.py) 中关于忽略外部身份的表述不影响平台行为。实测 Root Key 访问租户 `fs/ls` 返回 403 和 `PERMISSION_DENIED`。平台拒绝 Root 身份、错租户、错误用户和缺失身份，绝不靠额外请求头切换租户。

### trusted 受信服务

将服务端 OV_AUTH_MODE 和平台 AUTH_MODE 同时设置为 `trusted`。服务端必须设置强随机 OV_ROOT_KEY，平台 TRUSTED_KEY 在该模式下使用同一受信实例的 OV_ROOT_KEY，作为 [受信鉴权插件](https://github.com/volcengine/OpenViking/blob/v0.5.10/openviking/server/auth/plugins/trusted.py) 需要的服务凭据。使用隔离网络及受限网关，仅允许平台服务访问，网关应剥离外部伪造身份头。此凭据能指定账号，泄露会影响所有租户。勿将该模式用在不受控的直接客户端。

平台发送 Bearer 凭据和从受信上下文生成的 `X-OpenViking-Account`、`X-OpenViking-User`。账号同上，用户为 `u` 加平台 actor_id 的相同摘要前缀。首次操作及短时缓存失效后检查 [GET /health](https://github.com/volcengine/OpenViking/blob/v0.5.10/openviking/server/routers/system.py) 中的 status、healthy、auth_mode、account_id、user_id 与 role，角色仅接受 user 或 admin。直连用户固定为 platform，trusted 还要求 root_api_key_required 为真。配置探测另查 `GET /ready` 的 `status=ready`。只通过容器就绪检查不能证明租户身份正确。

每个 Runtime 最多缓存 512 条成功的身份校验结果，键包含服务源、模式、租户、操作者和凭据摘要。命中不延长有效期，鉴权拒绝立即淘汰，异常不写入成功记录，主动健康探测强制重验。缓存不包含业务授权或内容，每次数据请求仍发送凭据。服务端变更账号映射时可将 TTL 设为 0 并重启。

## 目录、导入与分层

[管理路由](../src/agent_platform/api/knowledge/spaces.py) 统一位于 `/admin/platform/knowledge-bases/spaces` 下，页面需要 `read` 权限，变更需要 `connections.manage`。由 [空间服务](../src/agent_platform/modules/knowledge/spaces.py) 校验资产授权，之后释放数据库会话中的事务锁，再通过 [异步适配器](../src/agent_platform/adapters/knowledge/openviking.py) 访问 [上游 REST 路由](https://github.com/volcengine/OpenViking/tree/v0.5.10/openviking/server/routers)。下表均为示意请求。

| 相对接口 | 用法 |
| --- | --- |
| GET /health | ready、unconfigured 或 unavailable，只返回脱敏说明 |
| GET、POST 集合 | 使用 offset 和 limit 分页，管理员可加 `include_cleanup=true` 查看 pending 和 failed 项。创建提交 `{"name":"售后"}` |
| GET、PATCH、DELETE /{id} | 详情、修改、撤权并清理。修改和删除传 `expected_revision`，冲突须刷新 |
| POST /{id}/cleanup | 仅管理员可重试已撤权库的远端清理，已清理则直接返回 |
| POST /{id}/browse | `{"path":"","tree":true,"limit":50,"offset":0}`，空相对路径代表根。单页最多 50 项，按 has_more 翻页 |
| POST /{id}/documents | `{"path":"","filename":"订单.md","content":"# 订单查询"}`，浏览器先用 UTF-8 解码本地文件 |
| DELETE /{id}/documents | `{"path":"订单.md"}`，目录递归删除，禁止用此接口删除库根 |
| POST /{id}/content | `{"path":"订单.md/订单.md","layer":"L2"}`，路径应取目录实际返回值 |
| POST /{id}/search | `{"query":"如何查询订单？","mode":"semantic"}` 或 `{"query":"订单","mode":"path"}`，最多 10 项 |

库根为 `viking://resources/<tenant_scope>/<kb_id>`，tenant_scope 与账号名相同，kb_id 是平台生成的 UUID。库根不带尾斜杠，仅追加子路径时使用斜杠。[路径契约](../src/agent_platform/modules/knowledge/resources.py) 逐段检查外部输入和上游返回值，拒绝跨库前缀、其他 scheme、保留域、隐藏路径、编码、回退、反斜杠、控制字符及不支持的兼容字符。最多 16 段，每段最多 200 字节，路径最多 1024 字符。正文中的 Viking 链接会被遮蔽，后续导航只使用已校验的独立 URI。

* 只接受单个安全文件名，扩展名为 .md、.markdown 或 .txt，非空 UTF-8 正文最大 256 KiB，导入接口请求体上限 1 MiB，拒绝二进制控制符、图片语法、data URI 和 svg、iframe、picture、object、embed 嵌入标签。原始文件名及 NFKC 形式须同时通过校验。没有远程 URL、服务端路径或客户端自填临时 ID 的导入入口。平台先用 `fs/stat` 排除已有目标，再将内存内容作为 multipart 的 `file` 发到 `POST /api/v1/resources/temp_upload`，校验 `result.temp_file_id` 后调用 `POST /api/v1/resources`。只提交 temp_file_id、确定的 to、wait=true、strict=true。
* 实测 `wait=false` 可先返回 task_id，此时 ls 仍可能 404。平台等待返回的 root_uri 与目标严格一致，status 为 success 且 Semantic 和 Embedding 均有正整数 processed 和整数零 error_count，且存在的 pending、in_progress 和 remaining 均为整数零时报告 indexed。缺少完成证据显示 pending，明确的处理错误显示 failed。索引失败保留编辑器草稿。超时在 knowledge.upload 审计中记为 unknown，应刷新目录和索引，勿盲目重传。同名预查与上传间存在并发窗口，多个写入可能冲突。撤权阻止新访问，但不能取消已经送达上游的写入。并发上传可能晚于删库完成，需按审计检查并清理同一根下的残留，禁止将旧 ID 重新授权。
* `fs/mkdir` 创建库根，`fs/ls` 和 `fs/tree` 返回 result 数组及 has_more。以 uri 和 isDir 决定导航，核对 rel_path。上游可为同名文件生成目录，例如上传 `订单.txt` 后在 `订单.txt/订单.md` 读取转换结果。L0 为 `content/abstract` 摘要，L1 为 `content/overview` 目录概览，文件的 L1 取父目录并返回 source_uri。L2 为文件 `content/read?raw=true`。目录直接读全文实测为 400 INVALID_ARGUMENT，平台显示 directory。已有资源尚无摘要或概览时显示 missing，不补造内容。
* `search/find` 使用库根 target_uri，只接收资源型命中。返回已校验的 uri、真实 score、层级摘要或概览及最多 300 字的片段。L0、L1 的索引文件映射至所属目录，忽略含临时路径的内部正文。路径模式用 `search/glob` 和固定根，用户只给名称，不接受自定义通配符，结果无分数。路径查找跳过已核验库内的伴生索引文件。单项摘要与概览各限 2048 字符。
* 标准成功响应为 `{"status":"ok","result":...}`，失败示例为 `{"status":"error","result":null,"error":{"code":"PERMISSION_DENIED","message":"…","details":{}}}`。非成功 HTTP 响应最多读取 64 KiB，结合 error.code 与 HTTP 状态分类，选填字段为 null 时按缺省处理。适配器只返回平台安全提示，区分身份拒绝、缺失、冲突、参数错误、限额、超时、协议异常和服务不可用。删除使用 `DELETE /api/v1/fs`，父目录的语义刷新仍可能 queued。上游调用和平台事务不能原子提交，禁止自动重试写操作。

## Agent、旧库与回退

在 Agent 工具配置中勾选知识库，保存并发布。最多绑定 10 个空间，旧配置默认为空。[只读工具](../src/agent_platform/adapters/agent_runtime/knowledge.py) 的 base_id 取值来自运行快照。先用 `knowledge_browse` 和 `knowledge_search` 定位，语义检索仅取 L0、L1 且关闭 read_content，随后用 `knowledge_read` 指定路径和层级。模型无法指定账号或密钥。工具将知识内容视为不可信资料，单次返回按 JSON 的 UTF-8 大小限 16 KiB，并标示 truncated。授权范围为接受快照、数据库固定修订、当前发布绑定或调试草稿的交集。外部读取前后均复核租约、调用者、权限与空间启停。读取耗时还受运行剩余时限约束。路径错误、缺失目标和无效查询可向模型返回安全纠偏提示，撤权、租约失效和服务故障仍中止。首条超大命中保留 URI 并截短文本。为防多轮复述，绑定知识库时模型尝试事件的输入、输出及流式失败快照整体遮蔽，保留计费和状态等元信息。真实模型和工具调用不受快照处理影响。工具事件和审计不保存查询及正文，获准交付的上下文仍可能进入对话与 SDK 检查点，应按业务数据管理。

平台沿用 `agent_asset` 和 `agent_asset_revision`，新类型 `openviking` 的修订仅保存库元信息。文件和索引留在上游，发布固定的是可用库范围，库内文档会随操作变化。创建先建上游根，再登记资产，登记失败可能留下无授权根。删除先校验权限、租户与 expected_revision，在同一事务中软删除、写入 cleanup_state=pending 修订和 knowledge.space.revoke 审计，提交前不探测上游。即使服务离线，库也不能再启用或被 Agent 访问。清理成功或资源已不存在时写入 cleaned 修订和 knowledge.space.removed 审计。身份探测 404 不能证明目录已删除。清理故障返回 502 KNOWLEDGE_CLEANUP 并保留 failed 修订，中断后也可能仍为 pending。管理员核对目录后可点“重试清理”，并发确认只记录一次成功，较晚失败不能覆盖成功或恢复授权。409 REVISION_CONFLICT 时管理台重新读取目录，用户须重新核对目标。

1. 基线中的 [旧问答](../src/agent_platform/modules/knowledge/README.md) 使用类型 `knowledge` 和固定修订，Workflow 依赖确定答复及原文引用。保留原管理接口和 `/knowledge-bases` 历史页面，旧修订不自动改写。无新增表、迁移或自动复制。
2. 迁移前备份平台数据库与上游卷。选定租户及原库修订，通过 `GET /admin/platform/knowledge-bases/{id}/articles?revision=...&offset=0&limit=30` 逐页导出，核对当前撤下记录，只迁移经授权且仍启用的内容。以条目 ID 命名 Markdown，保留原库 ID、修订、问题、其他问法、答复和来源。逐个导入新库并留存旧 ID 至新 URI 的核对清单。检查条数、L2、检索和隔离后显式绑定并重新发布。既有 Workflow 继续使用原固定问答。
3. 回退时先停止新调用并等待在途任务结束，恢复未绑定新工具的旧 Agent 版本和原 Workflow 配置。确认旧程序可以读取选定修订后再回滚应用，分别保留数据库、OpenViking 卷和密钥，禁止删卷或用完整建表脚本覆盖旧库。文档回退依赖上游备份，平台元信息修订不能恢复文件。

## 验证

使用独立测试数据库、Redis 和专属密钥运行以下检查。真实服务验收应在两种模式分别建立空间，上传文本、Markdown，浏览同名目录和文件，读取三层、查询、删除，再用第二个租户验证同名数据隔离和错误密钥拒绝。此次使用官方镜像与本地 OpenAI 兼容模型替身验证请求链路，固定向量不能评价检索相关性。上线前请以实际模型和已批准样本核验质量、费用及处理时限。

```sh
uv run python -m tools.schema_export --check
uv run pytest -q tests/unit/test_openviking.py tests/unit/test_knowledge_diagnostics.py
uv run pytest -q tests/integration/test_openviking.py tests/integration/test_knowledge_resource.py tests/integration/test_knowledge_workflow_execution.py
pnpm --dir web api:check
pnpm --dir web typecheck
pnpm --dir web test --maxWorkers=4 src/features/knowledge src/features/agents/KnowledgeBindings.test.tsx
```
