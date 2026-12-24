"""Agent 八页签配置契约；草稿可不完整，发布和运行执行完整校验。"""
from typing import Annotated, Final, Literal

from pydantic import Field, field_validator, model_validator

from agent_platform.modules.agents.skill_package import (
    SkillPackage,
    SkillPackageLimits,
    SkillTextFile,
)
from agent_platform.modules.agents.tool_contracts import (
    ListResourceScope as ListResourceScope,
)
from agent_platform.modules.agents.tool_contracts import (
    ResourcePermissions as ResourcePermissions,
)
from agent_platform.modules.agents.tool_contracts import (
    SkillManagementLimits as SkillManagementLimits,
)
from agent_platform.modules.agents.tool_contracts import (
    SkillResourceScope as SkillResourceScope,
)
from agent_platform.modules.agents.tool_contracts import ToolBindingLimits
from agent_platform.modules.connections.doris_schemas import DatabaseExecutionBinding, DorisBinding
from agent_platform.modules.policies.schemas import DorisMajorVersion, JsonObject, StrictModel
from agent_platform.modules.runs.schemas import RunLimits


class AgentDefaults:
    """缺字段历史配置的兼容默认；新建草稿由独立工厂显式给出推荐预算。"""

    MODEL_OUTPUT_TOKENS: Final = 4096
    TIMEOUT_SECONDS: Final = 120
    MODEL_CALLS: Final = 10
    TOOL_CALLS: Final = 20
    TOKENS: Final = 32000
    RETENTION_DAYS: Final = 30


class AgentCreationDefaults:
    """新建草稿的推荐预算及配置边界。单次输出可按模型能力调高。"""

    MODEL_RETRIES: Final = 2
    MODEL_CONTEXT_MIN_TOKENS: Final = 1000
    MODEL_OUTPUT_TOKENS: Final = 160_000
    MAX_MODEL_OUTPUT_TOKENS: Final = 524_288
    CONTEXT_INPUT_TOKENS: Final = 128000
    TIMEOUT_SECONDS: Final = RunLimits.MAX_DEADLINE_SECONDS
    MODEL_CALLS: Final = 10000
    TOOL_CALLS: Final = 100000
    TOTAL_TOKENS: Final = 1000000000


class AgentToolLimits:
    """固定配置的工具容量；不改变单次运行的调用预算。"""

    MAX_KNOWLEDGE_BASES: Final = 10
    MAX_BUILTINS: Final = ToolBindingLimits.MAX_BUILTINS


class ModelSelection(StrictModel):
    """发布时交叉验证连接能力；字段缺省保留历史语义，新建推荐值由创建工厂提供。"""

    connection_id: str = ""
    model_id: str = ""
    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, gt=0, le=1)
    max_tokens: int = Field(
        default=AgentDefaults.MODEL_OUTPUT_TOKENS,
        ge=1,
        le=AgentCreationDefaults.MAX_MODEL_OUTPUT_TOKENS,
    )
    streaming: bool = True


class ModelRetryOptions(StrictModel):
    """只重试尚未释放输出的单次模型请求；次数不含首次调用。"""

    max_retries: int = Field(default=0, ge=0, le=2)
    backoff_seconds: float = Field(default=0.5, ge=0, le=5)


class RequestModelSelection(ModelSelection):
    """null取消单请求时限；缺字段保留历史30秒，SDK自身重试始终关闭。"""

    request_timeout_seconds: int | None = Field(default=30, ge=1, le=300)
    retry: ModelRetryOptions = Field(default_factory=ModelRetryOptions)




class PromptExample(StrictModel):
    """配置示例只进入请求临时前缀，不构成会话消息或工具回执。"""

    input: str | JsonObject
    output: str | JsonObject


class StructuredPromptOptions(StrictModel):
    """显式协议2验证用户值；与历史封装 schema 的目标对象不同。"""

    protocol_version: Literal[2] = 2
    system_prompt: str = Field(default="你是企业协作助手。基于证据分析，所有规则变更必须人工审核。", max_length=32000)
    task_template: str = Field(default="{input}", max_length=16000)
    input_schema: JsonObject = Field(default_factory=dict)
    output_schema: JsonObject | None = None
    input_mode: Literal["text", "json"] = "text"
    output_mode: Literal["text", "json_schema"] = "text"
    allowed_variables: list[Literal["input", "policy_id", "thread_id", "scenario"]] = Field(default=["input"], max_length=4)
    examples: list[PromptExample] = Field(default_factory=list, max_length=8)


class SkillBinding(StrictModel):
    """固定 Skill 版本，恢复不会读取最新内容。"""

    skill_id: str
    revision: int = Field(ge=1)
    enabled: bool = True




class MCPBinding(StrictModel):
    """v4 固定连接上的进一步收权；空白名单不授予任何远端能力。"""

    connection_id: str = Field(min_length=1, max_length=36)
    allowed_tools: list[str] = Field(default_factory=list, max_length=100)
    timeout_seconds: int = Field(default=30, ge=1, le=120)

    @model_validator(mode="after")
    def unique_tools(self) -> "MCPBinding":
        if len(set(self.allowed_tools)) != len(self.allowed_tools) or any(not name.strip() for name in self.allowed_tools):
            raise ValueError("MCP 工具名称不得为空或重复")
        return self


class ScopedToolOptions(StrictModel):
    """v4 以具名绑定替代裸 MCP ID；旧协议不能吞掉本对象的新字段。"""

    builtin: list[str] = Field(default_factory=list, max_length=AgentToolLimits.MAX_BUILTINS)
    knowledge_base_ids: list[Annotated[str, Field(min_length=1, max_length=36)]] = Field(
        default_factory=list, max_length=AgentToolLimits.MAX_KNOWLEDGE_BASES
    )
    mcp_connections: list[MCPBinding] = Field(default_factory=list, max_length=10)
    doris_connections: list[DorisBinding] = Field(default_factory=list, max_length=10)
    database_connections: list[DatabaseExecutionBinding] = Field(default_factory=list, max_length=10)


class WorkspaceOptions(StrictModel):
    """只作用于 SDK StateBackend；不提供主机路径、shell 或共享文件系统。"""

    mode: Literal["thread_draft", "read_only"]


class MemoryOptions(StrictModel):
    """保留期由平台清理而非Store隐式TTL；缺失预算保留历史默认，新建工厂另行指定。"""

    enabled: bool = True
    cross_thread: bool = False
    retention_days: int = Field(default=AgentDefaults.RETENTION_DAYS, ge=1, le=365)
    context_token_budget: int | None = Field(
        default=16000, ge=1000, le=AgentCreationDefaults.CONTEXT_INPUT_TOKENS
    )


class ExecutionOptions(StrictModel):
    """调用次数及总token各自独立；历史缺省总额度不随新建推荐值改变。"""

    timeout_seconds: int | None = Field(
        default=AgentDefaults.TIMEOUT_SECONDS, ge=1, le=AgentCreationDefaults.TIMEOUT_SECONDS
    )
    max_model_calls: int = Field(
        default=AgentDefaults.MODEL_CALLS, ge=1, le=AgentCreationDefaults.MODEL_CALLS
    )
    max_tool_calls: int = Field(
        default=AgentDefaults.TOOL_CALLS, ge=1, le=AgentCreationDefaults.TOOL_CALLS
    )
    max_tokens: int = Field(default=AgentDefaults.TOKENS, ge=100, le=AgentCreationDefaults.TOTAL_TOKENS)
    max_concurrency: int = Field(default=1, ge=1, le=16)


class GovernedExecutionOptions(ExecutionOptions):
    """v4 可增加内置工具中断，不能移除发布及全部 MCP 的强制中断。"""

    interrupt_tools: list[str] = Field(default_factory=list, max_length=AgentToolLimits.MAX_BUILTINS)


class AgentBasicOptions(StrictModel):
    """版本化业务分类与新会话默认策略；不承载身份或额外授权。"""

    scenario: str = Field(default="general", min_length=1, max_length=120, pattern=r".*\S.*")
    default_policy_id: str | None = Field(default=None, min_length=1, max_length=36)


class AgentConfig(StrictModel):
    """唯一可执行配置；版本历史读取使用原始JSON，不通过本类型补字段升级。"""

    schema_version: Literal[4] = 4
    basic: AgentBasicOptions = Field(default_factory=AgentBasicOptions)
    model: RequestModelSelection = Field(default_factory=RequestModelSelection)
    prompt: StructuredPromptOptions = Field(default_factory=StructuredPromptOptions)
    skills: list[SkillBinding] = Field(default_factory=list, max_length=20)
    tools: ScopedToolOptions = Field(default_factory=ScopedToolOptions)
    memory: MemoryOptions = Field(default_factory=MemoryOptions)
    execution: GovernedExecutionOptions = Field(default_factory=GovernedExecutionOptions)
    workspace: WorkspaceOptions = Field(default_factory=lambda: WorkspaceOptions(mode="thread_draft"))
    permissions: ResourcePermissions = Field(default_factory=ResourcePermissions)

    @classmethod
    def for_creation(cls) -> "AgentConfig":
        """供新建API和默认值导出共用；解析历史JSON时不得调用或回填本工厂。"""
        return cls(
            schema_version=4,
            basic=AgentBasicOptions(),
            model=RequestModelSelection(max_tokens=AgentCreationDefaults.MODEL_OUTPUT_TOKENS, request_timeout_seconds=None,
                                        retry=ModelRetryOptions(max_retries=AgentCreationDefaults.MODEL_RETRIES)),
            prompt=StructuredPromptOptions(),
            tools=ScopedToolOptions(),
            memory=MemoryOptions(context_token_budget=None),
            execution=GovernedExecutionOptions(
                timeout_seconds=None,
                max_model_calls=AgentCreationDefaults.MODEL_CALLS,
                max_tool_calls=AgentCreationDefaults.TOOL_CALLS,
                max_tokens=AgentCreationDefaults.TOTAL_TOKENS,
            ),
            workspace=WorkspaceOptions(mode="thread_draft"),
        )

    @model_validator(mode="before")
    @classmethod
    def explicit_saved_fields(cls, value: object) -> object:
        """明确序列化为最新版的配置必须完整，内部默认工厂不用于补全旧持久正文。"""
        if isinstance(value, dict) and value.get("schema_version") == 4:
            if not {"basic", "model", "prompt", "tools", "execution", "workspace"}.issubset(value):
                raise ValueError("最新固定配置缺少必要字段")
            prompt = value.get("prompt")
            if isinstance(prompt, dict) and prompt.get("protocol_version") != 2:
                raise ValueError("最新固定配置需要明确提示词协议2")
        return value

    @model_validator(mode="after")
    def unique_bindings(self) -> "AgentConfig":
        """绑定必须唯一且额外中断已选择；关闭记忆时不保留跨会话读取。"""
        if self.memory.cross_thread and not self.memory.enabled:
            raise ValueError("跨会话经验需要启用会话上下文复用")
        for values in (self.tools.builtin, self.tools.knowledge_base_ids, [item.connection_id for item in self.tools.mcp_connections],
                       [item.skill_id for item in self.skills], self.execution.interrupt_tools):
            if len(values) != len(set(values)):
                raise ValueError("绑定及中断名称不得重复")
        if not set(self.execution.interrupt_tools).issubset(self.tools.builtin):
            raise ValueError("额外中断必须属于已选择的内置工具")
        return self

    @property
    def mcp_ids(self) -> list[str]:
        """固定具名MCP绑定的连接标识，不授予登记目录外工具。"""
        return [item.connection_id for item in self.tools.mcp_connections]

    @property
    def extra_interrupt_tools(self) -> frozenset[str]:
        """强制中断由目录装配，这里仅返回用户额外要求。"""
        return frozenset(self.execution.interrupt_tools)



class LatestConfigCommand(StrictModel):
    """新建/修改边界共用明确协议检查；不是历史配置解析器。"""

    @model_validator(mode="before")
    @classmethod
    def explicit_config_protocol(cls, value: object) -> object:
        """请求中的原始配置不能借缺省值变成新协议；省略整份新建配置仍可创建默认草稿。"""
        if isinstance(value, dict) and isinstance(value.get("config"), dict):
            config = value["config"]
            prompt = config.get("prompt")
            if config.get("schema_version") != 4 or not isinstance(prompt, dict) or prompt.get("protocol_version") != 2:
                raise ValueError("配置需要明确schema_version=4及prompt.protocol_version=2")
        return value


class CreateAgentCommand(LatestConfigCommand):
    """创建未发布草稿，必填字段留待发布校验。"""

    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    visibility: Literal["private", "tenant"] = "tenant"
    config: AgentConfig = Field(default_factory=AgentConfig.for_creation)




class UpdateAgentCommand(LatestConfigCommand):
    """CAS 保存；每次保存产生不可变 revision。"""

    expected_revision: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    enabled: bool | None = None
    visibility: Literal["private", "tenant"] | None = None
    config: AgentConfig


class AgentListQuery(StrictModel):
    """目录分页；指定策略时只统计启用且生效修订允许协作的候选。

    profile_id 仅缩小同一授权目录，用于恢复已有选择，不放宽可见性或可用性。
    """

    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=30, ge=1, le=100)
    policy_id: str | None = Field(default=None, min_length=1, max_length=36)
    profile_id: str | None = Field(default=None, min_length=1, max_length=36)
    include_deleted: bool = False


class AgentVersionQuery(StrictModel):
    """在数据库先过滤发布事实再分页，不限制为最近一百个历史版本。"""

    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=30, ge=1, le=100)
    published: bool | None = None


class ModelCatalogQuery(StrictModel):
    """单个固定资产修订内的有界模型目录查询。"""

    revision: int | None = Field(default=None, ge=1)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=30, ge=1, le=100)


class RevisionCommand(StrictModel):
    """发布针对操作者看到的草稿版本。"""

    expected_revision: int = Field(ge=1)


class RollbackAgentCommand(StrictModel):
    """回退只移动已发布版本指针，不覆盖历史内容。"""

    revision: int = Field(ge=1)


class ModelCapabilities(StrictModel):
    """已保存能力的读取解释；保留旧缺省，不用新建策略改写已有修订。"""

    context_window: int | None = Field(default=None, ge=AgentCreationDefaults.MODEL_CONTEXT_MIN_TOKENS, exclude_if=lambda value: value is None,
                                       description="已声明模型上下文窗口；未知时不猜测，超窗后触发压缩")
    streaming: bool = True
    structured_output: bool = False
    temperature: bool = True
    top_p: bool = True

    @classmethod
    def unverified(cls) -> "ModelCapabilities":
        """新登记的保守声明；单一默认来源由ModelCapabilityDeclaration维护。"""
        return ModelCapabilityDeclaration()


class ModelCapabilityDeclaration(ModelCapabilities):
    """新建及显式能力更新只承认明确支持的项，未知能力不默认授予。"""

    streaming: bool = False
    structured_output: bool = False
    temperature: bool = False
    top_p: bool = False


def _capability_declaration_input(value: object) -> object:
    """内部完整能力对象按其明确布尔值使用；raw部分声明由新输入型补false。"""
    if isinstance(value, ModelCapabilities):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {key: item.model_dump(mode="json") if isinstance(item, ModelCapabilities) else item for key, item in value.items()}
    return value


class ModelCredential(StrictModel):
    """明文密钥仅存在入参和服务端解密结果，不返回管理页面。"""

    api_key: str = Field(min_length=1, max_length=4096, repr=False)


class ModelProbeCommand(StrictModel):
    """用已登记的一个模型执行一次有界测试。"""

    model_id: str = Field(min_length=1, max_length=256)


class ModelConnectionCommand(StrictModel):
    """登记模型端点、请求协议、能力及加密凭据。"""

    name: str = Field(min_length=1, max_length=120)
    provider: Literal["openai", "openai-compatible", "anthropic"] = "openai"
    preset_id: str | None = Field(default=None, min_length=1, max_length=48)
    base_url: str
    model_ids: list[str] = Field(min_length=1, max_length=100)
    capabilities: ModelCapabilityDeclaration = Field(default_factory=ModelCapabilityDeclaration)
    model_capabilities: dict[str, ModelCapabilityDeclaration] = Field(default_factory=dict, max_length=100)
    credential: ModelCredential

    @field_validator("capabilities", "model_capabilities", mode="before")
    @classmethod
    def normalize_capabilities(cls, value: object) -> object:
        return _capability_declaration_input(value)


class MCPCredential(StrictModel):
    """MCP Bearer 由服务端解析，禁止进入 Profile 或模型提示。"""

    bearer_token: str = Field(min_length=1, max_length=4096, repr=False)


class MCPConnectionCommand(StrictModel):
    """只允许管理员配置的显式远程连接及工具白名单。"""

    name: str = Field(min_length=1, max_length=120)
    url: str
    transport: Literal["streamable_http", "sse"] = "streamable_http"
    allowed_tools: list[str] = Field(default_factory=list, max_length=100)
    credential: MCPCredential | None = None


class CreateSkillCommand(StrictModel):
    """Skill 内容以 MySQL 为权威，文件只作为执行时的视图。"""

    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    content: str = Field(min_length=1, max_length=64000)
    files: list[SkillTextFile] = Field(default_factory=list, max_length=SkillPackageLimits.MAX_FILES - 1)

    @model_validator(mode="after")
    def validate_package(self) -> "CreateSkillCommand":
        SkillPackage.create(self.content, tuple(self.files))
        return self


class UpdateSkillCommand(StrictModel):
    """并发编辑不会覆盖已引用的 Skill 版本。"""

    expected_revision: int = Field(ge=1)
    content: str = Field(min_length=1, max_length=64000)
    files: list[SkillTextFile] = Field(default_factory=list, max_length=SkillPackageLimits.MAX_FILES - 1)


class AgentPolicyContext(StrictModel):
    """所选策略/候选的可信绑定；请求输入必须由服务验证后才能固定到运行。

    change_id 与 expected_revision 必须同时提供；会话可更新所见修订，不能换候选。
    旧会话 policy_id 可继续使用，但没有候选时工具必须显式指定目标。
    """

    policy_id: str = Field(min_length=1, max_length=36)
    change_id: str | None = Field(default=None, min_length=1, max_length=36)
    expected_revision: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def paired_candidate(self) -> "AgentPolicyContext":
        """避免仅绑定 ID 却没有并发版本的模糊写入。"""
        if (self.change_id is None) != (self.expected_revision is None):
            raise ValueError("change_id 与 expected_revision 必须同时提供")
        return self


class AgentDependencyBindings(StrictModel):
    """已发布 Profile 的非秘密依赖清单；凭据仍从启用资产实时解析。"""

    model_revision: int = Field(ge=1)
    mcp_revisions: dict[str, int] = Field(default_factory=dict, max_length=10)


class AdoptProfileRevisionCommand(StrictModel):
    """显式采用曾发布的配置；空期望值仅用于还未绑定版本的旧会话。"""

    expected_profile_revision: int | None = Field(ge=1)
    revision: int = Field(ge=1)
    reason: str = Field(min_length=5, max_length=2000)


class ThreadListQuery(StrictModel):
    """分页查询本人会话；精确编号读取仍受租户、所有者和 Profile 可见性约束。"""

    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=30, ge=1, le=100)
    profile_id: str | None = None
    thread_id: str | None = None
    policy_id: str | None = None
    change_id: str | None = None


class CreateThreadCommand(StrictModel):
    """会话归属来自可信身份；可选创建键用于响应丢失后的同请求核验。"""

    profile_id: str
    debug_revision: int | None = Field(default=None, ge=1)
    published_revision: int | None = Field(default=None, ge=1, exclude_if=lambda value: value is None)
    title: str = Field(default="新会话", max_length=120)
    policy_id: str | None = None
    policy_context: AgentPolicyContext | None = None
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=120)


class SendMessageCommand(StrictModel):
    """调试可用所见修订 CAS 采用新草稿；省略 CAS 保留旧固定修订协议。"""

    content: str = Field(default="", max_length=32000)
    structured_input: JsonObject | None = None
    idempotency_key: str = Field(min_length=1, max_length=120)
    debug_revision: int | None = Field(default=None, ge=1)
    policy_context: AgentPolicyContext | None = None
    expected_profile_revision: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def debug_adoption_requires_target(self) -> "SendMessageCommand":
        """普通对话不能利用调试采用字段改变已发布配置约束。"""
        if self.expected_profile_revision is not None and self.debug_revision is None:
            raise ValueError("调试采用必须同时指定 debug_revision")
        return self

    def idempotency_payload(self) -> JsonObject:
        """未提供 CAS 时保持旧消息摘要形状，避免新可选字段破坏历史重试。"""
        excluded = {"expected_profile_revision"} if self.expected_profile_revision is None else set()
        return self.model_dump(mode="json", exclude=excluded)


class ResumeAgentCommand(StrictModel):
    """恢复人工中断。卡片传入所见的 attempt 防止批准后续批次，旧客户端可省略。"""

    decision: Literal["approve", "reject"]
    review_id: str | None = None
    expected_attempt: int | None = Field(default=None, ge=1)


class AgentApprovalAction(StrictModel):
    """当前中断的一项工具调用，参数只提供已脱敏的有界预览。"""

    name: str
    args: JsonObject
    description: str | None = None
    args_truncated: bool = False


class PendingAgentApproval(StrictModel):
    """用户一次决定覆盖的全部动作，同一运行后续中断使用新的 attempt。"""

    attempt: int = Field(ge=1)
    actions: list[AgentApprovalAction]


class AgentRunDetail(StrictModel):
    """会话所有者可见的运行状态，等待时额外提供当前批次的确认卡片。"""

    id: str
    run_id: str
    thread_id: str
    status: str
    profile_revision: int
    writer_stopped: bool
    result: JsonObject | None
    error: JsonObject | None
    request_trace_id: str | None = None
    pending_approval: PendingAgentApproval | None = None


class PromptPreviewInput(StrictModel):
    """预览样例与发送共用用户数据形状，不含可信身份。"""

    content: str = Field(default="", max_length=32000)
    structured_input: JsonObject | None = None


class PromptPreviewCommand(LatestConfigCommand):
    """纯预览草稿；revision 防止在过时编辑上下文中误认结果。"""

    expected_revision: int = Field(ge=1)
    config: AgentConfig
    sample: PromptPreviewInput
    thread_id: str | None = None
    policy_context: AgentPolicyContext | None = None


class ScheduledAgentInput(StrictModel):
    """计划事务接受参数；调度窗口独立于用户 JSON，可信身份由另一参数传入。"""

    profile_id: str
    profile_revision: int = Field(ge=1)
    content: str
    request_id: str
    policy_id: str | None = None
    structured_input: JsonObject | None = None
    schedule_context: JsonObject | None = None
    timeout_seconds: int = Field(default=120, ge=1)
    max_attempts: int = Field(default=3, ge=1)


class UpdateModelConnectionCommand(StrictModel):
    """CAS 修改模型资产；credential 缺省或 null 均保留密钥，非空值才轮换。"""

    expected_revision: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    enabled: bool | None = None
    provider: Literal["openai", "openai-compatible", "anthropic"] | None = None
    preset_id: str | None = Field(default=None, min_length=1, max_length=48)
    base_url: str | None = None
    model_ids: list[str] | None = Field(default=None, min_length=1, max_length=100)
    capabilities: ModelCapabilityDeclaration | None = None
    model_capabilities: dict[str, ModelCapabilityDeclaration] | None = Field(default=None, max_length=100)
    credential: ModelCredential | None = None

    @field_validator("capabilities", "model_capabilities", mode="before")
    @classmethod
    def normalize_capabilities(cls, value: object) -> object:
        return _capability_declaration_input(value)


class UpdateMCPConnectionCommand(StrictModel):
    """连接更新产生不可变版本，allowed_tools 为空显式撤销全部远端工具。"""

    expected_revision: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    enabled: bool | None = None
    url: str | None = None
    transport: Literal["streamable_http", "sse"] | None = None
    allowed_tools: list[str] | None = Field(default=None, max_length=100)
    credential: MCPCredential | None = None


class UpdateSkillAssetCommand(StrictModel):
    """Skill 元数据、启停和内容共用 revision，不能覆盖运行固定的旧内容。"""

    expected_revision: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    enabled: bool | None = None
    content: str | None = Field(default=None, min_length=1, max_length=64000)
    files: list[SkillTextFile] = Field(default_factory=list, max_length=SkillPackageLimits.MAX_FILES - 1)


class AssetVersionQuery(StrictModel):
    """只读取版本元数据的数据库分页，不重复载入大正文。"""

    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=30, ge=1, le=100)


class DorisResourceQuery(AssetVersionQuery):
    """目录默认当前修订；明确历史修订时必须同时指定本租户连接。"""

    connection_id: str | None = Field(default=None, min_length=1, max_length=36)
    revision: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def history_requires_connection(self) -> "DorisResourceQuery":
        if self.revision is not None and self.connection_id is None:
            raise ValueError("历史修订必须指定连接")
        return self


class DatabaseResourceQuery(DorisResourceQuery):
    """账号模式连接目录；沿用有界分页和明确历史修订的参数规则。"""


class DatabaseResourceItem(StrictModel):
    """连接选择器的非秘密事实；can_execute 不保证源端授予任意 SQL 权限。"""

    connection_id: str
    name: str
    kind: Literal["sql", "doris"]
    doris_version: DorisMajorVersion | None = Field(default=None, exclude_if=lambda value: value is None)
    revision: int
    enabled: bool
    deleted: bool
    default_database: str | None
    can_execute: bool


class DatabaseResourcePage(StrictModel):
    """分页仅返回登记连接，不加载凭据、表列矩阵或探测外部数据库。"""

    items: list[DatabaseResourceItem]
    total: int


class RuntimePreviewCommand(LatestConfigCommand):
    """在当前编辑修订上预览 v4 运行解释，不保存或发布任何配置。"""

    expected_revision: int = Field(ge=1)
    config: AgentConfig
