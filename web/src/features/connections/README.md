# 数据连接界面

登记新连接的“测试连接”独立于提交，按当前配置和凭据调用候选测试接口，不要求名称、不保存或清空草稿；未应用JSON时禁用。列表“测试连接”直接开始，不打开测试抽屉。两处共用`useConnectionTest`，严格验证PASSED回执，成功短时Toast、失败持久Toast；防重并在卸载/隐藏/权限变化时取消和隔离迟到响应。`ConnectionTest.test.tsx`覆盖这些可观察行为。

目录使用 `WorkspaceFrame` 固定标题、横向软删除筛选和分页，`RowActions` 保留一个详情入口与省略号菜单。目录和详情的 `ConnectionStateToggle` 只改变当前启停许可：真实接口仅发送 `enabled`，没有修订 CAS 或原因字段。开关在请求和权威重读期间保持旧状态、禁止重复点击；网络、5xx、错误对象回执进入结果未知，同次仅允许核验重读。确定业务拒绝保留原状态；成功后的刷新失败只重读。动作重读失败只在动作附近显示完整错误，手动刷新恢复目录自己的错误反馈。

创建、编辑和详情使用全宽任务工作区。配置按基础信息、高级参数、原始配置分区；新建基础信息将连接地址、用户名和密码同屏呈现，凭据等宽相邻。主机宽列、端口短列，TLS 使用单一开关，CA 按需显示且有足够阅读宽度。字段容器按实际可用宽度分为一至三列。`ConnectionCreateForm` / `ConnectionEditor` 保留同一草稿和 `JsonEditor` 实例，切章节不丢未应用文本或秘密。保存区固定，隐藏必填字段失败时切回所属章节并聚焦首个无效控件；有效性检查只读取 `validity`，不在 invalid 事件中再次触发表单校验。

`presentation.ts` 将协议类型显示为 MySQL/Doris 2/Doris 4/HTTP API/Redis/Kafka；Doris 仍使用同一个 `kind=doris`，由固定修订的可空 `config.doris_version` 区分主版本。旧缺值显示“版本未声明”，不推断为 4。Redis 支持数据库编号与 TLS；Kafka 由 `KafkaConnectionFields` 配置 broker 列表、安全协议与 SASL 机制，用户名密码沿用受保护凭据表单，SSL 协议按需展示 CA。目标连接固定修订供策略输出选择，凭据不进入策略正文。目录与详情摘要优先名称、状态及修订，完整编号保留在技术信息；删除事实和历史仍可查阅。普通保存完成权威重读后使用 Toast，错误及未知结果继续持久展示。

## 按类型组织参数

`configuration.ts` 的能力目录同时约束 `ConnectionAdvancedFields` 的可见字段与 `useConnectionSave` 的提交投影，避免显示一套、发送另一套。SQL/MySQL 与 Doris 展示 SQLAlchemy 池容量、回收与 pre-ping；HTTP 展示独立总连接、保活与写入超时，其兼容基础/额外额度仅为留空容量项提供默认；Redis 展示真实 `max_connections` 组成，不伪称常驻/弹性池；Kafka 展示平台租约预算，该值不代表 Broker TCP 连接数。所有类型仍有平台额度等待、来源并发与排空限制。每组说明解释实际作用，高级区始终标注当前协议，字段宽度按组限制并随容器换列。

高级字段组明确采用块级排版，局部覆盖全局 `fieldset` 的 flex 规则，使说明段位于完整字段网格上方。网格使用自身容器宽度，560px 起两列、920px 起三列，桌面每列上限22rem；窄容器单列填满可用宽度。分组、输入边界和间距继续使用主题语义 token，不修改其它表单的全局布局。界面说明使用容量、空闲时间及继承行为等操作语言，SDK 名称只保留在开发文档。

切类型保留同一内存配置、凭据与未应用 JSON；返回后可继续输入，未应用 JSON 仍阻止提交。公开 JSON 编辑视图投影当前类型适用的已知字段；应用时保留其他协议已知字段的草稿，当前类型字段与未知扩展以新 JSON 为准，允许显式删除。提交再次投影后才进入不带默认值的 Zod 校验，不会重新填回 SQL/HTTP 等其它协议字段。未知扩展保留到请求，由服务端判定接受或拒绝，不在前端静默丢弃。新修订清理不适用字段，不修改历史修订事实或既有运行。凭据仍只在单向写入时发送，保留的其他协议秘密不触发空账号或空 Bearer 提交；不持久化浏览器存储，提交成功后清除秘密。

`ConnectionConfigurationSummary` 用具名分区解释当前与历史公开配置，完整 JSON 另按需展开。未显式记录的值明确显示“采用服务端默认值”，不拿当前前端默认值充当历史事实。该组件不读取秘密、不测试源端。连接目标、协议参数与原始证据共用公开快照，单项历史继续复用有界阅读窗。

验证增加 `ConnectionCapabilities.test.tsx`：覆盖五类型可见差异、未知扩展保留、不修改原草稿、实际 HTTP 创建请求不补回 SQL 默认字段、切类型保留秘密与无效 JSON、双向 JSON 应用保稿与扩展删除，以及未应用 JSON 的提交守卫。现有连接生命周期和提交防重测试继续执行。

Doris 默认端口为 9030，MySQL 为 3306。切换类型只更新尚未自定义的端口；显式输入或 JSON 应用端口即使等于默认值也受保护。数据库是可空的默认命名空间，不能作为账号访问范围的权限边界；用户名使用普通账号文案。新账号执行绑定由 Agent 模块配置，连接目录和详情不引导填写库表列矩阵。旧 `/doris-grants` URL 只显示旧协议兼容说明与返回详情入口，没有授权 GET，不推测历史授权；后端旧授权和旧运行事实继续保留。

`ConnectionOperations` 独立提供测试、池指标、历史、凭据轮换及软删除。历史从目录进入详情的全宽视图，首次访问才加载，访问后切区保留阅读状态。`ConnectionHistory` 分页读取真实修订，公开配置在独立有界阅读弹窗中显示。轮换使用有限宽度的居中 `FormDialog`，用户名和密码并列，兼容修订用 `ChoiceRow`；当前修订必选，跨页保留选择、最多 100 项。轮换仍使用凭据代次 CAS、逐修订验证；已提交后清秘密，只读重试。结果未知时保留输入但不重复轮换。

已创建连接的编辑页在基础信息中提供同一 `CredentialFields`，支持 MySQL、Doris、Redis 用户名/密码及已有 HTTP/Kafka 凭据契约。所有凭据字段初始为空，不读取历史秘密；全部留空时修订请求省略 `credential`、沿用原凭据，填写后随配置一起提交完整的新凭据。Redis 可仅填写密码使用默认账号。后端对新修订真实探测通过后才保存新凭据代次，默认仅新修订通过验证；需要保留历史修订时使用“轮换凭据”逐一选择并验证。凭据草稿参与离页保护，切章节保留输入，业务拒绝保稿，保存成功即清秘密；随后刷新失败只重读，不再次提交修订。

软删除保留 revision CAS、至少 5 字的原因和不可重新启用说明。目录与详情各有一个路由 Guard，合并轮换草稿和删除原因；弹窗本地关闭保护不另注册路由 blocker。取消或 POP 后继续编辑保稿，确认放弃只离开、不发送写入。身份、权限和对象变化销毁旧秘密及请求，迟到完成不能导航；秘密不进入 URL 或浏览器持久存储。创建/配置修订的结果未知仍明确提示先核对目录，不能将传输失败当作未提交。

验证命令：`pnpm --dir web exec vitest run src/features/connections`、本目录 eslint 和前端类型检查。客户端合成替身验证表单分区、隐藏校验、端口、只读启停、同步防重、未知不重发、软删原因、凭据独立阅读和保稿；真实浏览器响应式、外部连接、数据库账号权限与执行由集成流程单独验收。

## Doris 主版本

新建类型明确提供 Doris 2 / Doris 4，初始仅为新建表单选择 Doris 4；提交仍为 `kind=doris` 加类型化 `config.doris_version`。编辑使用单一版本选择器并保存新修订，历史缺值或 null 保持“版本未声明”，不回填为 4。列表、详情、高级参数和历史阅读共用 `ConnectionPresentation`，跨模块通过 `index.ts` 读取该公开投影。版本字段归入 `configuration.ts` 的 Doris 能力目录，切换其他协议保留草稿但提交时删除；JSON 删除当前 Doris 版本会保留未声明事实，非法版本拒绝且保留文本。验证见 `DorisVersions.test.tsx`。

## 数据库与 HTTP API 分离（2026-12-04）

连接与资源菜单按数据库连接管理、Http API 管理、MCP 连接管理、知识库管理、技能管理、大模型管理排列。对象表单名称与管理目录名称分开，避免将“管理”当作资源名拼进创建动作。

- `/connections` 仅显示 MySQL、Doris、PostgreSQL、SQL Server、ClickHouse、StarRocks、Redis；Kafka 等消息中间件不属于数据库管理范围，创建选项和数据库目录均排除。旧 Kafka 管理深链显示类型不支持，不开放数据库编辑操作。
- `/http-apis` 仅显示 `kind=http`。其独立创建入口固定 HTTP 类型，只提供 Base URL、HTTP 预算和单向凭据字段。
- 两类连接的详情、编辑、历史及返回来源使用所属目录路径；旧 HTTP `/connections/:id` 链接按真实连接类型跳转，不复制连接或改变公开编号、固定修订和凭据。
- 后端 `/connections?category=database|http` 在分页与计数前使用同一分组条件；不传 category 的旧内部调用保持原语义，Kafka历史协议和消息功能不因此删改。

PostgreSQL 使用 `kind=postgresql`、默认端口5432，复用 SQL 池参数和配置/凭据修订流程。运行驱动为 `postgresql+asyncpg`，支持真实连接探测及 Workflow 的参数化只读取数；使用 PostgreSQL SQL 方言与服务端只读事务，有界流式读取并保留截断事实。当前未开放 PostgreSQL 的 `database.execute` 账号写执行，MySQL/Doris 原有能力保持原协议。

SQL Server 使用 `kind=sqlserver`、默认端口1433，运行驱动为 `mssql+aioodbc`（ODBC Driver 18），支持连接测试及 Workflow 的 `tsql` 参数化只读取数，不能绑定 `database.execute`。容器需要 unixODBC，宿主还须安装 Microsoft ODBC Driver 18 并配置系统证书。当前本机没有隔离 SQL Server 实例，真实协议、权限与 TLS 验收仍待部署环境完成。

对应测试：`ConnectionCategories.test.tsx`、`tests/integration/test_connection_categories.py`、`tests/integration/test_postgresql_source.py`。PostgreSQL集成测试需明确设置隔离的 `AGENT_PLATFORM_POSTGRES_TEST_URL`；本地已使用真实临时实例验证，不把模型替身或假驱动当成源端验收。


## ClickHouse 与 StarRocks

- 新增独立 `kind=clickhouse` 与 `kind=starrocks`，可创建、修订、启停、轮换凭据、测试及固定为 Workflow 取数节点；原有编号和快照不改写。数据库目录包含这两类，继续排除 HTTP 与 Kafka。
- StarRocks 使用 MySQL 协议及 asyncmy 池，默认 FE query_port 9030，AUTOCOMMIT，不运行 Doris 版本检查；只读 SQL 使用具名参数 `:value`。本次不开放账号写执行或 Doris 专属授权工具。
- ClickHouse 使用独立 HTTP(S) 数据库适配器，填写主机、HTTP(S)端口、数据库与用户名/密码。新建默认 TLS 与8443；使用 HTTP 时关闭TLS并改为8123，不能填写原生TCP端口9000。凭据由原租约及秘密服务解析，不存进SQL或公开配置。
- ClickHouse 查询使用 `{value:UInt64}` 等有类型的值参数，下方输入绑定使用同名键；目前支持字符串、有限数值和布尔值，不支持复合、null及Identifier参数。服务端参数走 `param_`，固定 `readonly=1` 与JSON输出，拒绝写语句、自定义SETTINGS/FORMAT和外部表函数；需使用来源只读账号。
- ClickHouse 探测真正执行 `SELECT 1 AS ready`；查询遵守总期限、来源额度、行数及响应字节限制，保留截断事实，不返回源端异常正文。极大响应直接拒绝，不把不完整JSON当成功。
- 设计参考：[ClickHouse HTTP接口](https://clickhouse.com/docs/concepts/features/connect-to-clickhouse/protocols/http)、[StarRocks FE QueryPort](https://docs.starrocks.io/docs/sql-reference/sql-statements/cluster-management/nodes_processes/SHOW_FRONTENDS/)。
- 新增 `tests/unit/test_analytical_database_connectors.py` 覆盖协议、参数、预算与错误；目录集成使用真实平台MySQL。本地已完成真实 ClickHouse/StarRocks 验收，另见 `docs/analytical-database-verification.md` 与实库集成用例；原HTTP替身及池装配测试仍单独保留，不能替代实库结果。
