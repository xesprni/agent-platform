"""候选组件工具适配；共享领域服务，不建立Agent独有的规则与取数状态机。"""

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.modules.agents.schemas import AgentConfig
from agent_platform.modules.agents.tool_contracts import ToolConfiguration
from agent_platform.modules.agents.tool_names import ComponentToolNames
from agent_platform.modules.changes.component_schemas import (
    BindConnectionAction,
    CandidateComponentLimits,
    CandidateComponentPageQuery,
    ComponentRef,
    DeleteOperationCommand,
    DeleteRuleSetCommand,
    DraftPatchAction,
    OperationQuery,
    PatchCandidateCommand,
    RemoveListBindingAction,
    RuleSetQuery,
    UnbindConnectionAction,
    UpsertListBindingAction,
    UpsertNodeAction,
    UpsertOperationCommand,
    UpsertRuleSetCommand,
)
from agent_platform.modules.changes.components import CandidateComponentService
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.kafka_triggers.input_schemas import (
    KafkaInputPreviewCommand,
    KafkaInputSourcePageQuery,
    KafkaInputSourceQuery,
)
from agent_platform.modules.kafka_triggers.input_sources import KafkaInputSourceService
from agent_platform.modules.policies.jdm_contract import JdmContract
from agent_platform.modules.policies.kafka_input_contracts import KafkaInputEntry
from agent_platform.modules.policies.schemas import (
    ConnectionSnapshot,
    DataOperation,
    JsonObject,
    StrictModel,
)
from agent_platform.shared.contracts import DomainError, InputRejectedError
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


class ComponentTargetInput(StrictModel):
    """工具可省略绑定候选；业务服务的严格Command仍要求明确change_id。"""

    change_id: str = Field(default="", max_length=36)


class ComponentRevisionInput(ComponentTargetInput):
    """省略时只能采用接受上下文及本run已提交修订，不查询latest。"""

    expected_revision: int | None = Field(default=None, ge=1)


class ComponentPageInput(ComponentTargetInput):
    """候选组件有界目录。"""

    offset: int = Field(default=0, ge=0)
    limit: int = Field(
        default=CandidateComponentLimits.DEFAULT_PAGE_SIZE,
        ge=1,
        le=CandidateComponentLimits.MAX_PAGE_SIZE,
    )


class RuleSetInput(ComponentTargetInput):
    """读取指定JDM，不下载整个候选。"""

    rule_ref: ComponentRef


class UpsertRuleSetInput(ComponentRevisionInput):
    """工具侧只允许省略可信候选目标，JDM仍由原严格业务Command消费。"""

    rule_ref: ComponentRef
    content: JsonObject = Field(description=JdmContract.CONTENT_DESCRIPTION)


class DeleteRuleSetInput(ComponentRevisionInput):
    """按所见修订删除明确规则集。"""

    rule_ref: ComponentRef


class OperationInput(ComponentTargetInput):
    """读取或静态检查指定数据操作。"""

    operation_ref: ComponentRef


class UpsertOperationInput(ComponentRevisionInput):
    """操作正文复用正式DataOperation，不建立另一份取数schema。"""

    operation_ref: ComponentRef
    operation: DataOperation


class DeleteOperationInput(ComponentRevisionInput):
    """按所见修订删除明确数据操作。"""

    operation_ref: ComponentRef


class PatchDraftInput(ComponentRevisionInput):
    """复用业务具名动作联合，只在工具层允许省略可信目标与修订。"""

    actions: list[DraftPatchAction] = Field(
        min_length=1, max_length=CandidateComponentLimits.MAX_PATCH_ACTIONS
    )


class KafkaInputSourceInput(ComponentTargetInput):
    """读取指定触发器的精确修订；策略归属由候选与服务端校验。"""

    trigger_id: str = Field(min_length=1, max_length=36)
    revision: int = Field(ge=1)


class KafkaInputPreviewInput(ComponentTargetInput):
    """纯预览模型提供的合成样例；不读取 Kafka 或创建策略运行。"""

    mapping: KafkaInputEntry
    sample: JsonObject
    input_schema: JsonObject = Field(default_factory=dict)


COMPONENT_TOOL_SCHEMAS: dict[str, type[BaseModel]] = {
    ComponentToolNames.PATCH: PatchDraftInput,
    ComponentToolNames.RULESETS_LIST: ComponentPageInput,
    ComponentToolNames.RULESETS_GET: RuleSetInput,
    ComponentToolNames.RULESETS_UPSERT: UpsertRuleSetInput,
    ComponentToolNames.RULESETS_DELETE: DeleteRuleSetInput,
    ComponentToolNames.OPERATIONS_LIST: ComponentPageInput,
    ComponentToolNames.OPERATIONS_GET: OperationInput,
    ComponentToolNames.OPERATIONS_UPSERT: UpsertOperationInput,
    ComponentToolNames.OPERATIONS_DELETE: DeleteOperationInput,
    ComponentToolNames.OPERATIONS_VALIDATE: OperationInput,
    ComponentToolNames.KAFKA_SOURCES_LIST: ComponentPageInput,
    ComponentToolNames.KAFKA_SOURCES_GET: KafkaInputSourceInput,
    ComponentToolNames.KAFKA_INPUT_PREVIEW: KafkaInputPreviewInput,
}

COMPONENT_MUTATIONS = frozenset(
    {
        ComponentToolNames.PATCH,
        ComponentToolNames.RULESETS_UPSERT,
        ComponentToolNames.RULESETS_DELETE,
        ComponentToolNames.OPERATIONS_UPSERT,
        ComponentToolNames.OPERATIONS_DELETE,
    }
)

COMPONENT_TOOL_PERMISSIONS = {
    name: Permission.EDIT if name in COMPONENT_MUTATIONS else Permission.READ
    for name in COMPONENT_TOOL_SCHEMAS
}

COMPONENT_TOOL_DESCRIPTIONS: dict[str, str] = {
    ComponentToolNames.PATCH: "用具名动作一次修改候选图/schema/连接、名单、Kafka输入映射或执行兜底；set_fallback的value含result及可选business_id_field，后者从本次运行绑定业务编号，clear_fallback移除配置；需所见revision，不接受任意JSON路径",
    ComponentToolNames.RULESETS_LIST: "分页发现候选包内规则集名称、摘要与消费者，不读取整包正文",
    ComponentToolNames.RULESETS_GET: "读取候选包内指定JDM规则集与候选revision",
    ComponentToolNames.RULESETS_UPSERT: "按候选revision添加或替换指定规则集，保留其他显式配置并使旧校验批准失效",
    ComponentToolNames.RULESETS_DELETE: "删除未被图或嵌套决策引用的规则集；有消费者时返回引用保护错误",
    ComponentToolNames.OPERATIONS_LIST: "分页发现候选包内固定数据操作及摘要",
    ComponentToolNames.OPERATIONS_GET: "读取指定数据操作与非秘密连接摘要，不访问来源",
    ComponentToolNames.OPERATIONS_UPSERT: "先读取候选核对连接别名，再按revision维护只读取数定义；features键须与outputs一致，保存后用data_operations.validate静态校验；保存不表示已执行或获准模拟",
    ComponentToolNames.OPERATIONS_DELETE: "删除未被消费者引用的数据操作，禁止静默级联",
    ComponentToolNames.OPERATIONS_VALIDATE: "静态检查指定数据操作，execution_status为NOT_RUN；真实模拟使用rules.simulate且须已发布取数基线",
    ComponentToolNames.KAFKA_SOURCES_LIST: "分页发现当前候选策略的Kafka触发器及消息Schema摘要，不访问Broker或读取消息原文",
    ComponentToolNames.KAFKA_SOURCES_GET: "读取当前候选策略所绑定触发器的精确修订Schema及可选JSON Pointer字段，不追随latest",
    ComponentToolNames.KAFKA_INPUT_PREVIEW: "用消息样例纯预览Kafka字段映射与Schema校验；返回NOT_RUN，不提交运行，不产生模拟证据或外部输出",
}


class CandidateToolAdapter:
    """Gateway负责目标与身份；本适配检查触及资源并委托原候选业务服务。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def require_resources(
        self, session: AsyncSession, arguments: BaseModel, actor: Actor, *, config: AgentConfig | ToolConfiguration
    ) -> None:
        """只检查本次触及的资源；别名须解析实际snapshot.id，不能当授权ID。"""
        if isinstance(arguments, PatchDraftInput):
            for action in arguments.actions:
                if isinstance(action, BindConnectionAction):
                    self._connection_scope(action.connection_id, config)
                if isinstance(
                    action, UpsertListBindingAction
                ) and not config.permissions.list_scope.permits(action.binding.list_id):
                    raise DomainError("LIST_SCOPE_FORBIDDEN", "名单绑定超出Profile授权范围", 403)
            if any(isinstance(action, UpsertNodeAction) for action in arguments.actions):
                candidate = await RuleService(session, self.settings, autocommit=False).get(
                    arguments.change_id, actor
                )
                self._require_node_resources(candidate.bundle, arguments, config)
        if isinstance(arguments, UpsertOperationInput):
            candidate = await RuleService(session, self.settings, autocommit=False).get(
                arguments.change_id, actor
            )
            connections = candidate.bundle.get("connections")
            raw = (
                connections.get(arguments.operation.connection_ref)
                if isinstance(connections, dict)
                else None
            )
            if raw is None:
                raise InputRejectedError(
                    "CONNECTION_NOT_FOUND",
                    "数据操作的 connection_ref 不是当前候选中已绑定的连接别名，本次保存未执行",
                    422,
                    correction="先用 rules.get 读取当前候选的 connections；connection_ref 必须使用其中的别名，不能填写连接UUID、数据库名或表名。"
                    "仅在明确需要且有授权时通过 rules.patch_draft 显式绑定；不要自动换连接或重做已有操作。",
                )
            self._connection_scope(ConnectionSnapshot.model_validate(raw).id, config)

    @classmethod
    def _require_node_resources(
        cls, bundle: JsonObject, arguments: PatchDraftInput, config: AgentConfig | ToolConfiguration
    ) -> None:
        """新增来源节点同样检查实际资源；按整批最终绑定支持同次合法新增。"""
        raw_connections, raw_lists = bundle.get("connections"), bundle.get("list_bindings")
        connections = dict(raw_connections) if isinstance(raw_connections, dict) else {}
        lists = dict(raw_lists) if isinstance(raw_lists, dict) else {}
        for action in arguments.actions:
            if isinstance(action, BindConnectionAction):
                connections[action.alias] = {"id": action.connection_id}
            elif isinstance(action, UnbindConnectionAction):
                connections.pop(action.alias, None)
            elif isinstance(action, UpsertListBindingAction):
                lists[action.alias] = action.binding.model_dump(mode="json")
            elif isinstance(action, RemoveListBindingAction):
                lists.pop(action.alias, None)
        operations = bundle.get("operations")
        for action in arguments.actions:
            if not isinstance(action, UpsertNodeAction):
                continue
            operation_ref, list_ref = action.node.config.operation_ref, action.node.config.list_ref
            operation = (
                operations.get(operation_ref)
                if isinstance(operations, dict) and operation_ref
                else None
            )
            connection_ref = (
                operation.get("connection_ref") if isinstance(operation, dict) else None
            )
            connection = (
                connections.get(connection_ref) if isinstance(connection_ref, str) else None
            )
            connection_id = connection.get("id") if isinstance(connection, dict) else None
            if isinstance(connection_id, str):
                cls._connection_scope(connection_id, config)
            binding = lists.get(list_ref) if list_ref else None
            list_id = binding.get("list_id") if isinstance(binding, dict) else None
            if isinstance(list_id, str) and not config.permissions.list_scope.permits(list_id):
                raise DomainError("LIST_SCOPE_FORBIDDEN", "来源节点名单超出Profile授权范围", 403)

    @staticmethod
    def _connection_scope(connection_id: str, config: AgentConfig | ToolConfiguration) -> None:
        if connection_id not in config.permissions.connection_ids:
            raise DomainError("CONNECTION_SCOPE_FORBIDDEN", "连接超出Profile授权范围", 403)

    async def execute(
        self, session: AsyncSession, name: str, arguments: BaseModel, actor: Actor
    ) -> JsonObject:
        """所有写操作使用调用方事务，返回顶层id/revision供可信会话推进。"""
        service = CandidateComponentService(session, self.settings, autocommit=False)
        result: BaseModel
        payload = arguments.model_dump(mode="json")
        if name == ComponentToolNames.KAFKA_SOURCES_LIST and isinstance(
            arguments, ComponentPageInput
        ):
            result = await KafkaInputSourceService(session, self.settings).list(
                KafkaInputSourcePageQuery.model_validate(payload), actor
            )
        elif name == ComponentToolNames.KAFKA_SOURCES_GET and isinstance(
            arguments, KafkaInputSourceInput
        ):
            try:
                result = await KafkaInputSourceService(session, self.settings).get(
                    KafkaInputSourceQuery.model_validate(payload), actor
                )
            except DomainError as error:
                self._reject_kafka_source(error)
                raise
        elif name == ComponentToolNames.KAFKA_INPUT_PREVIEW and isinstance(
            arguments, KafkaInputPreviewInput
        ):
            try:
                result = await KafkaInputSourceService(session, self.settings).preview(
                    arguments.change_id,
                    KafkaInputPreviewCommand.model_validate(
                        arguments.model_dump(exclude={"change_id"})
                    ),
                    actor,
                )
            except DomainError as error:
                self._reject_kafka_source(error)
                raise
        elif name == ComponentToolNames.PATCH and isinstance(arguments, PatchDraftInput):
            result = await service.patch(PatchCandidateCommand.model_validate(payload), actor)
        elif name == ComponentToolNames.RULESETS_LIST and isinstance(arguments, ComponentPageInput):
            result = await service.list_rulesets(
                CandidateComponentPageQuery.model_validate(payload), actor
            )
        elif name == ComponentToolNames.RULESETS_GET and isinstance(arguments, RuleSetInput):
            result = await service.get_ruleset(RuleSetQuery.model_validate(payload), actor)
        elif isinstance(arguments, UpsertRuleSetInput):
            result = await service.upsert_ruleset(
                UpsertRuleSetCommand.model_validate(payload), actor
            )
        elif isinstance(arguments, DeleteRuleSetInput):
            result = await service.delete_ruleset(
                DeleteRuleSetCommand.model_validate(payload), actor
            )
        elif name == ComponentToolNames.OPERATIONS_LIST and isinstance(
            arguments, ComponentPageInput
        ):
            result = await service.list_operations(
                CandidateComponentPageQuery.model_validate(payload), actor
            )
        elif name == ComponentToolNames.OPERATIONS_GET and isinstance(arguments, OperationInput):
            result = await service.get_operation(OperationQuery.model_validate(payload), actor)
        elif isinstance(arguments, UpsertOperationInput):
            result = await service.upsert_operation(
                UpsertOperationCommand.model_validate(payload), actor
            )
        elif isinstance(arguments, DeleteOperationInput):
            result = await service.delete_operation(
                DeleteOperationCommand.model_validate(payload), actor
            )
        elif name == ComponentToolNames.OPERATIONS_VALIDATE and isinstance(
            arguments, OperationInput
        ):
            result = await service.validate_operation(OperationQuery.model_validate(payload), actor)
        else:
            raise DomainError("TOOL_NOT_ALLOWED", "候选组件工具未实现", 403)
        return JSON_OBJECT_ADAPTER.validate_python(result.model_dump(mode="json"))

    @staticmethod
    def _reject_kafka_source(error: DomainError) -> None:
        """仅来源读取/纯预览拒绝可反馈；发布与运行的同码校验保持原语义。"""
        if error.code == "KAFKA_MAPPING_SOURCE_UNAVAILABLE":
            raise InputRejectedError(error.code, error.message, error.status_code, correction=(
                "本次来源读取或预览未产生策略执行。请读取当前候选的消息来源目录，"
                "选择精确来源修订并使用服务端返回的 Schema 与摘要；不要伪造快照或自动追随最新版本。"
            )) from error
