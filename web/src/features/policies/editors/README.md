# 策略属性编辑器

## 职责与入口

`PolicyCanvas` 持有视图选择与当前会话坐标，业务数据始终由父级的 `PolicyBundle` 提供。`NodeInspector` 按节点类型装配 `DataOperationEditor`、`MappingEditor`、`SchemaFieldsEditor` 和 `QualityEditor`。所有修改通过同一 `onChange(bundle)` 汇入草稿；保存、检查、模拟、CAS 和发布继续由既有 `ChangeEditor` 与后端负责。

- context/output：输入绑定与类型；执行器实际透传绑定，不把未执行的 expressions 暴露成可用计算功能。
- data：选择/创建包内操作、参数化 SQL 或 HTTP 方法/相对路径、输入参数类型、输出映射/类型、超时、行/字节上限与质量策略。
- feature/aggregate：具名 ZEN 表达式、输入绑定、输入/输出类型与条件。
- ruleset 在节点内直接编写条件和输出表达式。独立模拟仅向 ZEN 提交规则与节点输入。

## 固定依赖与资源

`ConnectionPicker` 使用可取消、有界分页请求读取 `/connections`。用户显式选择时，仅复制 id/revision/kind/config/secret_ref 公开快照，固定键为 `id@rN`。不会同步 latest，不接收明文凭据，不新增保存端点。多个节点使用相同包内操作时，修改影响所有引用节点，界面明确显示引用数。没有登记连接读取权限或请求失败时保留原包并显示错误；已固定连接仍可查看。

SQL 使用 `:参数名`，对应节点输入绑定。HTTP GET 绑定查询参数，POST 发送绑定 JSON；POST 仍须声明为只读。实际只读语义、授权、资源预算、拓扑与引用由服务端最终检查。

## 绑定和画布

`graphAdapter.bindingDependencies` 从 `nodes.<id>.<path>` 推导数据边；多字段同源合并显示。带 `binding:` 前缀的派生边不会回写为控制边；删除原本可见的连线会清理对应控制依赖和目标节点中原先引用该来源且未改写的绑定，同次回调新增或改写的绑定保留。显式控制边仍独立保存；同一对节点有控制边时不重复绘制数据边，数据依赖抽屉仍显示全部字段。节点删除后的剩余引用仍由服务端检查，不因视图隐藏而跳过校验。新增节点使用当前包内唯一的 kind\_序号，既有节点 ID 保持不变。

JDM 1.52.0 的 `renderNode` 接收真实 `MinimalNodeProps.selected`；选择变化打开对应属性。属性下拉调用公开 `GraphRef.triggerNodeSelect`。不用猜测 `onNodeClick` 接口。当前会话保留拖动坐标；跨保存/刷新布局持久化尚无后端字段，不写入执行 schema 的未知字段冒充支持。

## Schema 和兼容

前端已知字段做具名 Zod 校验，未知字段 passthrough 保留供高级模式诊断。未知字段可能被后端严格 schema 拒绝；保留不等于承诺可以执行。类型表单只修改明确选择的 properties/required，其他关键字、复杂类型和约束原样保存。无法结构化展示的复杂 Schema 使用明确高级入口，避免将布尔 schema、联合类型等转换丢失。

字段映射使用“新增具名字段→编辑值→移除”，重复名称显示错误而不覆盖。高级 JSON 需显式应用，未应用文本不属于草稿。只读/PUBLISHED 的实际编辑禁用由父级传入，组件不产生第二套权限判断或提交路径。

## RuleSet 模板

`ruleset-template.json` 是完整 input→decisionTable→output 的示例。金额 amount ≥ 1000 返回 REVIEW，否则 PASS；这只是可修改的教学起点，必须按场景调整并通过检查、模拟和人工审核。模板每次克隆，文件之间不共享可变对象。图边保留编辑器要求的 `type: "edge"`，服务端 ZEN 亦已验证可加载执行。

## 验证

- `pnpm --dir web exec vitest run src/features/policies/graphAdapter.test.ts src/features/policies/PolicyCanvas.test.tsx src/features/policies/editors`：类型、快照、SQL/HTTP、映射重复、未知 schema 保留、派生边往返和模板结构。
- `pnpm --dir web typecheck` 与相关 ESLint。
- 任务报告记录真实 Python ZEN 的模板求值；前端 `PolicyCanvas.test.tsx` 使用 JDM 渲染替身，不能替代真实浏览器选中、决策表单元格、保存刷新和服务端模拟验收。

## v2 特征契约

FeatureContractEditor/FeatureTemporalEditor/TemporalParametersEditor 分别编辑字段声明、时间口径和可信参数，写回同一个最新 v2 bundle。界面不提供旧契约升级或双版本编辑；旧版本由响应边界受控拒绝，历史正文保留原始 JSON 读取。外部字段必须明确单位、窗口、水位和历史可用时间，再走服务端检查与审核，不能由采集时刻推断。

命名输出改名通过 featureContractDraft 保留已有类型约束；失联定义明确列出。新增可识别特征绑定自动带入最小输入类型和 x-feature-unit，已有目标声明保留供冲突检查。SchemaFieldsEditor 可编辑单位与接受 null。源的窗口起止通过专用可信参数表送到 SQL/HTTP；从滚动改回无窗口会清空不再适用的响应边界路径。高级 JSON 编辑保留未修改约束，最终服务端严格校验。

NodeTrace 的 FeatureEvidence 组件展示逐字段质量、消费性、降级、三类时间、窗口、固定定义/schema 引用；来源包摘要保留采集时身份，不假冒候选重新采集。数据仍只通过原有受授权的运行证据接口取得。

`FeatureContractEditor.test.tsx` 覆盖可观察表单写回、改名不丢高级约束、复杂 schema 拒绝自动升级、升级取消/本地确认、只读及字段证据。真实浏览器与本机来源集成另验，不用这些组件测试替代端到端证据。

## 节点属性排版

节点属性栏按画布宽度调整，窄屏恢复上下布局。新建节点从基本信息开始，普通节点依次选择输入和配置执行。分支汇合直接配置路径映射，规则集另有输出格式和调试步骤。顶部可直接切换步骤，底部可回退或前进。切换步骤保留输入，返回画布后仍需保存草稿。

输入可从请求或上游点选，亦可按名绑定请求、自定义路径、改名和移除。数据节点先选择输入，再选择操作与连接、配置 SQL 或 HTTP、映射输出。输入参数可以插入 SQL 光标处，HTTP 预览按方法展示参数。执行条件、取数预算、质量与原始 JSON 按需展开，折叠保留未应用输入。连接固定修订、只读取数和输出契约保持不变。
# 名单查询编辑

名单功能已移除：新增节点目录不再提供名单查询，旧节点只显示下线提示，服务端预检拒绝其执行。

`listLookupDraft.ts` 仅保留旧配置字段的类型读取，不发起查询，不恢复名单编辑能力。

