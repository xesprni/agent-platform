# 策略编译契约

业务 ID 的接入、查询及必填规则见[接入说明](../../../../docs/policy-business-id-api.md)。`business_id_maintenance.py`仅供本次未上线验证配置直接维护：`PolicyBusinessIdMaintenanceService.plan/apply`接收可信人工Actor与精确版本/候选清单，持久化依赖由Database注入。plan保留原文及摘要，apply行锁/CAS后在短ORM事务中修改配置和审计，不访问连接器。

`with_business_id_input`为对象输入增加必填编号，不改变其它规则；旧格式不自动升级，复杂不兼容输入返回BUSINESS_ID_SCHEMA_CONFLICT。固定样例使用BusinessIdSampleScope明确指定每个编号，只改inputs、不改expected_result。维护候选产生新revision并清检查/审批，原Review/Publication/Run保持原事实。清单需受保护保存，可用于按原字段核对恢复；应用前后环境/租户/摘要不匹配拒绝，重复apply重读同回执。

`PolicyBundle` 是发布时固定的边界模型。`PolicyCompiler().compile(bundle)` 校验节点/操作/连接引用、无环依赖、输出可达性、预算、JSON Schema、显式连线类型、受限表达式和纯规则 JDM，返回不可变 `PreparedPlan`。`plan.bundle` 每次返回独立对象，修改草稿不会污染已编译计划。

可运行样例见 `tests/fixtures/policy_bundle.json`。业务图包含 `context/data/list_lookup/feature/ruleset/aggregate/output`；输入绑定为 `request.amount` 或 `nodes.risk.decision`。Data 节点引用冻结的 operation，名单节点引用固定字段契约，RuleSet 引用纯 JDM 文件。Feature/Aggregate 用 ZEN 表达式从相同输入计算具名输出；Feature额外要求完整类型、单位和时间来源，普通请求数据的纯计算使用Aggregate。字段之间没有隐含求值顺序。需要顺序计算时拆为依赖节点。

## 实时名单节点

`list_lookup` 通过 `config.list_ref` 引用 `bundle.list_bindings` 中的 `PolicyListBinding`，必须且只能绑定全部 match_fields。字段类型与契约摘要经 Compiler 验证，检查/发布/回退经 RuleService 核对同租户真实定义修订。完整合成例见 `tests/fixtures/list_policy_bundle.json`，使用时需替换成已登记名单返回的 binding，不能手填摘要冒充定义。

名单成员更新对新查询即时生效，节点输出 matched、list_kind、entry_id、values 及实际修订/查询时间等证据。联合字段全部相等才命中；正常未命中保持 OK，成员信息为 null。停用、契约不兼容和查询故障是明确错误。RuleSet/聚合决定黑白冲突的最终结论，成员可空字段连线需要可空消费类型。

`ListLookupSnapshot` 先持久并重读后才交给下游，键固定字段契约、规范输入与原运行授权，不包含实时 data_revision。原运行恢复或回放复用实际已消费结果；缺快照报 SNAPSHOT_MISSING，不查当前名单。实时查询不能改写为 run.as_of_time 之前的历史特征，首期不直接作为派生 Feature 的来源，不接受历史水位/最大年龄配置。

验证：`tests/unit/test_list_policy_execution.py` 使用真实 ZEN 检查快照编排、联合输入、类型与错误；`tests/integration/test_list_policy_execution.py` 使用真实本机 MySQL/名单服务验证完整审核发布、成员变更、新模拟、固定回放与新查询覆盖不足。

`input_schema/output_schema` 支持 JSON Schema；禁止外部 `$ref`。明确声明时检查静态连线，未声明时不能保证静态字段类型，运行时仍验证已声明边界。JSON Schema 不替代数据库授权。表达式不执行 Python，纯 JDM 禁止 functionNode、自定义回调和网络节点，嵌套 decisionNode 只能引用本包并保持无环。引用最长链包含根文件最多32个文件，由 `JdmContract.MAX_RULE_DEPTH` 统一编译和执行上限；共享/兄弟引用按最长路径计算，不累计文件总数。全部规则（包括当前业务图未引用者）都参与检查，超过上限返回 `RULE_DEPTH_EXCEEDED` 并定位规则文件；存在循环仍返回 `CYCLIC_RULE`。真实引擎边界验证见 `tests/unit/test_jdm_reference_depth.py`。

Compiler 不执行外部连接测试，也不代表审核批准；应用层必须验证所有连接权限、环境注册能力并完成人工审核发布。它抛出可识别的 DomainError，例如 `CYCLIC_GRAPH/INVALID_RULE/BINDING_TYPE_MISMATCH`，调用方保存失败检查项而不是显示“通过”。

运行 `uv run pytest tests/unit/test_policy_execution.py` 验证真实 ZEN、类型和图契约。锁定的 zen-engine 0.53 使用固定内容的回调 loader；官网新版本 static loader 配置不适用于这个版本。

## 已发布快照与默认值演进

执行已持久化 JSON 必须用 `compile_snapshot(raw, expected_digest)`，不能先 model_validate/model_dump 再当作历史身份。它复制输入、验证原始摘要、完整执行同一编译预检，返回 `snapshot_json/bundle_digest`（原始固定身份）及 `bundle_json/execution_digest`（现行 schema 补默认值后的执行内容）。前者用于运行结果和消费证据，后者只用于 ZEN 有界缓存；当前契约的稀疏/规范化 JSON 可以复用引擎，但不能复用另一份原始摘要。`plan.snapshot` 与 `plan.bundle` 均返回独立对象。

Worker、模拟与回放保留原始快照，不回写历史发布/Run/数据快照摘要；RunService.complete 的严格匹配不放宽。取数证据键继续使用原始 operation/connection 以及固定输入、授权和 as_of，回放缺失报错，绝不自动转为实时取数。新候选改变连接/操作声明后依然需要相应证据，不按猜测把不同声明合并。

`tests/fixtures/legacy_policy_bundle.json` 仅供历史原文保留及拒绝测试。`test_legacy_bundle_execution.py` 使用ORM插入旧不可变事实，验证正式/通用/模拟/回放受理拒绝，既有旧队列在Worker外部I/O前失败，原Run、Snapshot与摘要不被重写。当前格式稀疏JSON补默认值仍保持原始身份隔离；不能把这种执行缓存规范化用于跨格式升级。

## v2 特征契约

当前仅支持显式整数 `schema_version=2`。缺失、v1、布尔、字符串、浮点和未来格式均以 `POLICY_CONTRACT_UNSUPPORTED` 拒绝；保存容错不会吞掉版本错误。旧发布与运行只能按原始JSON读取，不再执行、回退或作为新模拟/回放版本。v2 在 DataOperation.features 与 Feature 节点 config.features 为每个命名输出声明 `value_schema/unit/window/missing/freshness/temporal`。字段声明必须与 outputs/expressions 精确对应，不能另写 output_schema；生成输出 schema 仅用于执行预检，不写回固定包。所有创建、保存、审核发布、受理与Worker共用当前格式边界，其他模块的schema版本独立。

每拥有者最多 128 个特征、每包最多 1024 个；单字段 schema 最多 16 KiB，校验器缓存最多 256 项，另受既有整包/节点/快照体积限制。

职责分为 `feature_contracts.py` 的严格 DTO/有界常量与生成 schema、`feature_validation.py` 的发布预检、`feature_evaluator.py` 的纯质量计算；Runner 负责实际请求、固定快照与消费，不在校验器内建立连接或 ORM 会话。完整合成示例见 `tests/fixtures/feature_bundle_v2.json`，实际连接需替换为已登记并获授权的固定快照；该 fixture 不代表生产数据质量证明。

- 类型：基础 type 必须明确，原 JSON Schema 的范围/枚举/内部引用继续有效。允许 null 由 missing 统一表达。SQL Decimal 仍保持字符串，不自动转为浮点；字符串与数值连线不兼容。
- 单位：消费者 input_schema.properties.<绑定名>.x-feature-unit 必须精确相同；integer 可以连接 number，其他类型不自动转换。单位不能从数值识别或自动换算，换算必须是经审核的表达式。
- 窗口：none 或 rolling；后者为 `[as_of-end_offset-duration, as_of-end_offset)`，单位为秒、UTC，duration 1..31536000，offset 0..31536000。time_parameters 将实际起止参数送入 SQL/HTTP，普通绑定不能覆盖。SQL 必须有真正的命名占位符，字符串注释里的相似文字不计。
- 时间：as_of 是服务端接受时间；event_time 是来源业务事件/指标生效时间；available_at 是来源当时可读取时刻；source_watermark 是完整摄入水位，captured_at 是本次实际采集。来源时间通过明确路径读取原始响应，必须带时区 RFC3339，不猜来源时区、不补 now。available_at 晚于 as_of 拒绝，事件/水位未来时刻拒绝，水位年龄等于最大值有效。rolling 同时要求实际响应边界匹配且水位覆盖 window_end。平台不能证明任意 SQL 聚合逻辑，仅验证受管理来源的参数与口径断言。
- 缺失：fail 阻止消费，allow_null 向可空输入交付 null 并保留 MISSING/degraded 证据；缺失事实本身仍必须提供有效的来源时间和水位，不能用 null 绕过时间检查。零、false、空数组按类型判断，不因 truthiness 当作缺失。allow_null 不覆盖错误类型、超时、截断、陈旧或未知时间。可选节点不能将来源错误变 null。
- 派生：首批保守把全部绑定当来源，要求已声明特征。源 available/event 取最大、水位取最小；不同滚动窗口或重标窗口拒绝。无输入常量用 none/not_applicable；没有可信来源水位的非空派生值仍拒绝，不能靠表达式补值伪造新鲜度。computed_at 不替代来源时间。

数据证据用现有 fenced RunSnapshot JSON，增加 evidence_schema_version=2、operation_digest、connection_digest、field_evidence。字段证据含定义引用、类型摘要、单位、质量/可消费性和各时刻；temporal_kind 直接记录固定声明的 source/derived/constant，旧证据缺此字段时仅历史读取为null未知，当前复用要求精确匹配声明的temporal_kind，否则拒绝且不补采；不从空时间推断常量，也不回写原快照。界面区分来源采集时间、派生证据记录/计算时间；常量来源时间明确不适用。window_start/end 保存来源实际边界，expected_window_start/end 单独保存声明计算的预期，失败时不把预期伪装为实际；派生证据随 trace 保存并引用输入。旧Envelope缺版本或为1时以 `FEATURE_EVIDENCE_VERSION_UNSUPPORTED` 拒绝复用，禁止重新采集补造；历史JSON仍原样读取，未知时间不回填。正常/失败取数证据都先固定再消费；网络异常按既有预算处理，确定性质量错误不标 SOURCE_UNAVAILABLE。

回放比较固定 operation/connection/contract/input/as_of，不要求来源 bundle_digest 等于候选摘要。候选只改规则时复用原采集证据且其来源摘要保持不变；改变操作、窗口或契约后 key 不匹配，报 SNAPSHOT_MISSING，不按同名字段猜测迁移、不重新请求数据。来源已经保存之后，未来重试也不能替换为后来数据。租约 fencing、DATA_READ 和成功提交摘要校验均沿用既有流程。

主要错误：FEATURE_DECLARATION_MISSING、FEATURE_SCHEMA_CONFLICT、FEATURE_UNIT_MISMATCH、FEATURE_NULLABILITY_MISMATCH 在编译阶段阻止发布；FEATURE_MISSING、FEATURE_TYPE_MISMATCH、FEATURE_TIME_UNKNOWN/INVALID、FEATURE_STALE、FEATURE_NOT_YET_AVAILABLE、FEATURE_WINDOW_MISMATCH/INCOMPLETE/INCOMPATIBLE 在执行证据中说明原因；FEATURE_EVIDENCE_MISMATCH 拒绝不匹配快照且不重新采集。错误消息不包含原始数据值。

验证入口：`test_feature_contracts.py`（类型/单位/null、实际 ZEN、微秒时间边界、可信参数、内部引用、窗口与候选复用），`test_feature_replay.py`（本机真实 HTTP+MySQL+ZEN、原证据等值复制、候选规则变化、变更窗口零采集拒绝、晚到值持久证据），以及既有 `test_legacy_bundle_execution.py`。真实来源测试使用独立固定合成事件/可用时间/水位，响应按收到的窗口过滤，不仅回显请求时间冒充完整水位。

Runner 可注入 MetricsRecorder，默认 NullMetrics；每个最终节点记录封闭 node_kind/quality 的计数及秒耗时。允许 null 的字段缺失仍可能是节点 OK，详细降级事实查字段证据，不用节点指标宣称字段完整。

## 未上线开发数据维护

`contract_maintenance.py` 的 `PolicyContractMaintenanceService.plan/apply` 仅处理显式列出的本租户旧草稿和旧生效指针，单类上限50。CLI为 `python -m agent_platform.entrypoints.policy_contract_maintenance`。默认plan只读，0600清单保存将修改字段的原文备份和精确摘要；apply需要新鲜完整备份、隔离恢复证明、清单/环境摘要及停写确认。

无DATA/operations、无既有features/time_parameters且全部消费者required的旧纯计算可在新revision转为Aggregate，并完整通过当前编译。不能证明等价的外部来源草稿状态改ARCHIVED，默认候选列表排除，历史直接读取保留；归档拒绝保存、检查、送审、批准与模拟。旧active撤销后，可变草稿的新revision重置相应基线并清检查，绝不自动制造批准/发布。原发布、审核、运行、报告和会话不写入。

apply按策略/草稿稳定顺序锁定并比对冻结字段，活动运行/启用计划或计划后修改均拒绝；同清单并发/重复执行返回同一维护事实，异常整笔回滚。维护审计包含数量、原因、清单摘要和维护ID。回退应从受控备份提取精确对象并检查后续修改，不能覆盖已产生新事实的整个库。验证入口为 `test_policy_contract_current.py`、`test_policy_contract_maintenance.py`；真实MySQL证明CAS、并发、回滚和跨租户边界。

## 内部键与公开资源引用

策略、候选、审核和发布采用内部自增键及数字外键；公开API和配置包继续使用独立UUID。版本行没有独立公开UID，以策略UUID和版本号定位；版本目录的字符串`id`格式为`<policy_uid>:<version>`。`PolicyResponse.from_policy`及`RuleService.project_change/project_publication`显式投影公开身份，不能对新ORM实体直接使用旧`from_attributes`响应。维护清单同样只保存公开资源引用，事务内再解析和锁定数字键。

## Workflow 业务域

目录的 `business_domain` 可从接口契约的 `WorkflowBusinessDomain` 枚举中选择。多个流程可以属于同一业务域。HTTP 创建流程时提交名称与业务域，服务端按公开流程 ID 生成唯一场景码。传入明确 `scenario` 的既有集成继续使用原场景码。没有分类的历史流程返回 `business_domain: null`。

`GET /admin/riskcenter/policies?business_domain=wallet` 精确匹配业务域。原 `business` 查询参数继续按执行场景片段匹配，两者可组合使用。调整归属使用 `PATCH /admin/riskcenter/policies/{id}/business-domain`，提交 `business_domain` 和上次读到的 `expected_business_domain`。冲突返回 409，成功写入审计。分类操作只更新流程目录，运行仍使用原场景码、版本及触发器关联。
