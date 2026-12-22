"""候选内组件的局部维护契约；可信身份及资源授权不属于模型参数。"""

from __future__ import annotations

from typing import Annotated, Final, Literal

from pydantic import Field, field_validator

from agent_platform.modules.lists.contracts import PolicyListBinding
from agent_platform.modules.policies.jdm_contract import JdmContract
from agent_platform.modules.policies.kafka_input_contracts import KafkaInputEntry
from agent_platform.modules.policies.llm.contracts import PolicyAssetBinding
from agent_platform.modules.policies.schemas import (
    DataOperation,
    JsonObject,
    PolicyEdge,
    PolicyFallback,
    PolicyGraph,
    PolicyNode,
    StrictModel,
)


class CandidateComponentLimits:
    """单次读取和修改的固定上限；整体正文另受平台payload预算限制。"""

    DEFAULT_PAGE_SIZE: Final = 30
    MAX_PAGE_SIZE: Final = 100
    MAX_PATCH_ACTIONS: Final = 50
    MAX_REFERENCE_LENGTH: Final = 160


ComponentRef = Annotated[
    str,
    Field(
        min_length=1, max_length=CandidateComponentLimits.MAX_REFERENCE_LENGTH, pattern=r".*\S.*"
    ),
]


class CandidateComponentQuery(StrictModel):
    """读取明确候选；租户与权限由独立actor提供。"""

    change_id: str = Field(min_length=1, max_length=36)


class CandidateComponentPageQuery(CandidateComponentQuery):
    """组件目录有界分页，排序按组件名称稳定进行。"""

    offset: int = Field(default=0, ge=0)
    limit: int = Field(
        default=CandidateComponentLimits.DEFAULT_PAGE_SIZE,
        ge=1,
        le=CandidateComponentLimits.MAX_PAGE_SIZE,
    )


class RuleSetQuery(CandidateComponentQuery):
    """读取候选内指定JDM规则集。"""

    rule_ref: ComponentRef


class OperationQuery(CandidateComponentQuery):
    """读取候选内指定数据操作。"""

    operation_ref: ComponentRef


class CandidateComponentCommand(CandidateComponentQuery):
    """修改以候选revision作CAS，不额外伪造组件状态机。"""

    expected_revision: int = Field(ge=1)


class UpsertRuleSetCommand(CandidateComponentCommand):
    """只替换指定规则集；不自动生成业务阈值。"""

    rule_ref: ComponentRef
    content: JsonObject = Field(description=JdmContract.CONTENT_DESCRIPTION)


class DeleteRuleSetCommand(CandidateComponentCommand):
    """删除前检查图与嵌套JDM消费者。"""

    rule_ref: ComponentRef


class UpsertOperationCommand(CandidateComponentCommand):
    """复用正式数据操作schema；草稿的完整发布检查仍单独执行。"""

    operation_ref: ComponentRef
    operation: DataOperation


class DeleteOperationCommand(CandidateComponentCommand):
    """删除仍被图引用的数据操作时拒绝。"""

    operation_ref: ComponentRef


class SetInputSchemaAction(StrictModel):
    """替换策略输入类型声明。"""

    action: Literal["set_input_schema"]
    value: JsonObject


class SetOutputSchemaAction(StrictModel):
    """替换策略输出类型声明。"""

    action: Literal["set_output_schema"]
    value: JsonObject


class SetFallbackAction(StrictModel):
    """设置策略级兜底及可选业务编号绑定，使用同一输出 Schema。"""

    action: Literal["set_fallback"]
    value: PolicyFallback


class ClearFallbackAction(StrictModel):
    """移除兜底配置；不改变既有运行接受时的固定版本。"""

    action: Literal["clear_fallback"]


class SetControlFlowVersionAction(StrictModel):
    """显式启用控制流协议；清除版本只适用于已移除控制节点的候选。"""

    action: Literal["set_control_flow_version"]
    value: Literal[1] | None

    @field_validator("value", mode="before")
    @classmethod
    def validate_version(cls, value: object) -> object:
        """与图版本共用严格整数校验，工具不得先转换布尔/字符串。"""
        return PolicyGraph.validate_control_version(value)


class UpsertNodeAction(StrictModel):
    """按稳定节点id添加或替换节点。"""

    action: Literal["upsert_node"]
    node: PolicyNode


class RemoveNodeAction(StrictModel):
    """移除节点；关联边和绑定必须由同批动作显式处理。"""

    action: Literal["remove_node"]
    node_id: ComponentRef


class AddEdgeAction(StrictModel):
    """添加一条显式控制依赖，重复边不重复保存。"""

    action: Literal["add_edge"]
    edge: PolicyEdge


class RemoveEdgeAction(StrictModel):
    """移除确切起终点的显式控制依赖。"""

    action: Literal["remove_edge"]
    edge: PolicyEdge


class BindConnectionAction(StrictModel):
    """只接收权威连接id/revision，由服务端解析固定快照。"""

    action: Literal["bind_connection"]
    alias: ComponentRef
    connection_id: str = Field(min_length=1, max_length=36)
    revision: int = Field(ge=1)


class UnbindConnectionAction(StrictModel):
    """移除未再被数据操作或结果目标引用的连接别名。"""

    action: Literal["unbind_connection"]
    alias: ComponentRef


class UpsertListBindingAction(StrictModel):
    """复用固定名单字段契约，服务端进一步校验当前可用性。"""

    action: Literal["upsert_list_binding"]
    alias: ComponentRef
    binding: PolicyListBinding


class RemoveListBindingAction(StrictModel):
    """移除未再被名单节点引用的字段契约。"""

    action: Literal["remove_list_binding"]
    alias: ComponentRef


class UpsertLlmBindingAction(StrictModel):
    """写入精确模型/Skill公开修订；保存服务批量核验真实资产、摘要和当前权限。"""

    action: Literal["upsert_model_binding", "upsert_skill_binding"]
    alias: ComponentRef
    binding: PolicyAssetBinding


class RemoveLlmBindingAction(StrictModel):
    """删除未被LLM节点引用的固定资源；引用保护在同一候选事务执行。"""

    action: Literal["remove_model_binding", "remove_skill_binding"]
    alias: ComponentRef


class UpsertKafkaInputAction(StrictModel):
    """替换指定触发器的消息映射，来源快照仍由服务端核验。"""

    action: Literal["upsert_kafka_input"]
    mapping: KafkaInputEntry


class RemoveKafkaInputAction(StrictModel):
    """只移除指定触发器的映射，之后该来源恢复标准消息协议。"""

    action: Literal["remove_kafka_input"]
    trigger_id: str = Field(min_length=1, max_length=36)


DraftPatchAction = Annotated[
    SetInputSchemaAction
    | UpsertKafkaInputAction
    | RemoveKafkaInputAction
    | SetOutputSchemaAction
    | SetFallbackAction
    | ClearFallbackAction
    | SetControlFlowVersionAction
    | UpsertNodeAction
    | RemoveNodeAction
    | AddEdgeAction
    | RemoveEdgeAction
    | BindConnectionAction
    | UnbindConnectionAction
    | UpsertListBindingAction
    | RemoveListBindingAction
    | UpsertLlmBindingAction
    | RemoveLlmBindingAction,
    Field(discriminator="action"),
]


class PatchCandidateCommand(CandidateComponentCommand):
    """相关图/绑定修改在一次候选保存中提交；任一失败整批不写入。"""

    actions: list[DraftPatchAction] = Field(
        min_length=1, max_length=CandidateComponentLimits.MAX_PATCH_ACTIONS
    )


class ComponentReference(StrictModel):
    """消费者位置用于解释引用保护，不包含模型指令或秘密。"""

    path: str
    kind: Literal["ruleset", "operation", "connection", "list_binding", "model_binding", "skill_binding", "node"]
    reference: str


class ComponentSummary(StrictModel):
    """单组件目录摘要，不下载整份正文。"""

    name: str
    content_digest: str
    references: list[ComponentReference] = Field(default_factory=list)


class CandidateComponentPage(StrictModel):
    """目录与固定候选revision一起返回，供后续CAS编辑。"""

    change_id: str
    revision: int
    items: list[ComponentSummary]
    total: int


class RuleSetView(StrictModel):
    """指定规则集原文及消费者；未执行JDM。"""

    change_id: str
    revision: int
    rule_ref: str
    content: JsonObject
    references: list[ComponentReference]


class OperationView(StrictModel):
    """指定操作原文及非秘密连接摘要；未访问外部来源。"""

    change_id: str
    revision: int
    operation_ref: str
    operation: JsonObject
    connection: JsonObject | None
    references: list[ComponentReference]


class CandidateMutationResult(StrictModel):
    """顶层id/revision用于本run已提交回执推进，不返回ORM对象。"""

    id: str
    policy_id: str
    revision: int
    content_digest: str
    status: str
    changed: list[str]


class OperationValidationIssue(StrictModel):
    """静态校验问题不含实际输入值或源端秘密。"""

    code: str
    message: str
    path: str


class OperationValidationResult(StrictModel):
    """VALID只表示静态定义有效，execution_status始终NOT_RUN。"""

    change_id: str
    revision: int
    operation_ref: str
    status: Literal["VALID", "INVALID"]
    execution_status: Literal["NOT_RUN"] = "NOT_RUN"
    issues: list[OperationValidationIssue]
