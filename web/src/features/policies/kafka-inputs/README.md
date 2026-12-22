# Kafka 消息输入编辑

此模块编辑策略候选 `bundle.kafka_inputs`。`KafkaInputsEditor` 由画布工具栏和上下文节点共用，映射属于策略，不属于节点。`MappingEditor` 负责一个触发器的固定来源、标准请求字段与业务输入；`KafkaInputPreview` 只向服务端请求纯预览，不创建运行或连接 Kafka。

来源目录按候选及触发器权限分页读取；详情读取精确修订，字段路径来自服务端 Schema 目录。映射保存来源修订、Schema 正文和摘要。来源变化仅提示，用户查看并明确采用后才更新固定 Schema，现有 Pointer 保留供重新核对。新策略可先创建停用触发器；没有声明 Schema 的来源不能新增映射。

标准字段必须显式选择；业务字段可选择嵌套对象、数组或整个消息正文，也可输入精确 JSON Pointer。字段目录是选择提示，执行前校验及 Pointer 求值均由后端执行。`mapping.ts` 只维护草稿并提供可选的策略输入 Schema 类型合并，冲突保留原约束。例：`data.amount` 选择 `/order/amount` 后，规则从 `request.amount` 或 `request.data.amount` 使用规范化值。

预览发送当前未保存映射、已应用消息示例及当前输入 Schema。防抖请求使用 AbortSignal 和请求序号隔离过期响应；错误保留输入并可重试。示例不进入 bundle。原始 JSON 未应用时暂停预览并阻止候选保存；已应用示例不阻止保存，但离开编辑位置前仍受现有 `PolicyDraftInputs` 保护。Drawer 关闭保留实例和样例。只读模式允许查看来源和预览，不能改映射。

协议额度来自生成的 `api/generated/kafkaInputConstraints.ts`。运行证据由消息模块展示；来源和目标字段的诊断不携带实际消息值。候选保存冲突、审核发布和路由离开保护继续由原有策略工作区管理。

验证：`npm --prefix web run test -- src/features/policies/kafka-inputs` 覆盖嵌套与整正文选择、停用来源、纯预览、取消/乱序、类型冲突、只读、显式 Schema 升级和未应用文本保护；触发器 Schema 交互在 `features/kafka-triggers/MessageSchemaEditor.test.tsx`。
