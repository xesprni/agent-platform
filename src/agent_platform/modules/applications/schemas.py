"""应用管理及开放业务的类型化契约；可信身份独立于可填写正文。"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StrictInt,
    field_validator,
    model_validator,
)

from agent_platform.modules.applications.constants import ApplicationLimits, ApplicationScope
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.identity.session_contracts import UtcDatetime
from agent_platform.modules.runs.business_identity import BusinessId
from agent_platform.modules.runs.models import RunStatus
from agent_platform.modules.runs.schemas import EvaluationRequestId, EvaluationSubjectId


class ApplicationInput(BaseModel):
    """新输入拒绝额外字段，防止身份或只读名称进入业务授权。"""

    model_config = ConfigDict(extra="forbid")


class ApplicationBudgets(ApplicationInput):
    """共享实例按数据库时钟执行；deadline与结果上限在接受时固定。"""

    requests_per_minute: int = Field(default=ApplicationLimits.DEFAULT_REQUESTS, ge=1, le=6000)
    burst: int = Field(default=ApplicationLimits.DEFAULT_BURST, ge=1, le=500)
    max_concurrent: int = Field(default=ApplicationLimits.DEFAULT_CONCURRENT, ge=1, le=1000)
    max_body_bytes: int = Field(default=ApplicationLimits.DEFAULT_BODY_BYTES, ge=1024, le=1048576)
    max_result_bytes: int = Field(
        default=ApplicationLimits.DEFAULT_RESULT_BYTES, ge=1024, le=1048576
    )
    token_requests_per_minute: int = Field(
        default=ApplicationLimits.DEFAULT_TOKEN_REQUESTS, ge=1, le=600
    )
    deadline_seconds: int = Field(default=ApplicationLimits.DEFAULT_DEADLINE_SECONDS, ge=1, le=3600)


class GrantInput(ApplicationInput):
    """只允许明确策略和有限叶子路径；空集合不代表全部。"""

    policy_id: UUID
    can_execute: bool = False
    can_read: bool = False
    allowed_output_paths: list[str] = Field(
        default_factory=list, max_length=ApplicationLimits.MAX_PATHS
    )

    @field_validator("allowed_output_paths")
    @classmethod
    def unique_paths(cls, value: list[str]) -> list[str]:
        """重复路径在边界归一化，路径语义由固定schema验证。"""
        return sorted(set(value))


class GrantView(BaseModel):
    """策略名称只由服务端目录投影。"""

    policy_id: str
    policy_name: str
    can_execute: bool
    can_read: bool
    allowed_output_paths: list[str]


class CredentialView(BaseModel):
    """可重复读取的凭据元数据，永不包含秘密或摘要。"""

    id: str
    name: str
    fingerprint: str
    enabled: bool
    created_at: UtcDatetime
    expires_at: UtcDatetime | None
    revoked_at: UtcDatetime | None
    last_used_at: UtcDatetime | None


class CredentialPage(BaseModel):
    """无秘密的同应用凭据历史分页。"""

    items: list[CredentialView]
    total: int


class ApplicationView(BaseModel):
    """管理侧安全摘要；所有身份均为公开UUID。"""

    id: str
    name: str
    description: str
    owner_id: str
    owner_name: str
    enabled: bool
    service_identity_id: str
    revision: int
    authz_revision: int
    scopes: list[ApplicationScope]
    grants: list[GrantView]
    budgets: ApplicationBudgets
    credentials: list[CredentialView]
    credential_total: int
    created_at: UtcDatetime
    last_used_at: UtcDatetime | None


class ApplicationPage(BaseModel):
    """有界管理目录。"""

    items: list[ApplicationView]
    total: int


class CreateApplication(ApplicationInput):
    """创建应用和独占service主体，operation_id只可消费一次。"""

    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    owner_id: UUID | None = None
    operation_id: UUID


class UpdateApplication(ApplicationInput):
    """CAS资料与启停；变更不恢复历史凭据或授权。"""

    expected_revision: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    owner_id: UUID | None = None
    enabled: bool | None = None
    reason: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def action_reason(self) -> "UpdateApplication":
        """启停属于安全动作，必须留下原因。"""
        if self.enabled is not None and not self.reason.strip():
            raise ValueError("应用启停需要原因")
        return self


class UpdateGrants(ApplicationInput):
    """完整替换能力与资源集合，不能通过只读policy_name覆盖目录。"""

    expected_revision: int = Field(ge=1)
    scopes: list[ApplicationScope] = Field(max_length=2)
    grants: list[GrantInput] = Field(max_length=ApplicationLimits.MAX_GRANTS)
    reason: str = Field(default="授权调整", min_length=1, max_length=500)

    @model_validator(mode="after")
    def unique_grants(self) -> "UpdateGrants":
        """拒绝重复目标，避免相同策略分支合并扩大授权。"""
        if len({item.policy_id for item in self.grants}) != len(self.grants):
            raise ValueError("策略授权不能重复")
        self.scopes = sorted(set(self.scopes))
        return self


class UpdateBudgets(ApplicationInput):
    """预算变更不延长旧运行固定截止。"""

    expected_revision: int = Field(ge=1)
    budgets: ApplicationBudgets
    reason: str = Field(default="预算调整", min_length=1, max_length=500)


class IssueCredential(ApplicationInput):
    """签发长期凭据，只接收名称和单次操作标识，不接受到期或轮换参数。"""

    name: str = Field(min_length=1, max_length=120)
    operation_id: UUID


class CredentialIssued(BaseModel):
    """只在提交成功的首次签发交付；未知响应通过元数据核验。"""

    credential: CredentialView
    client_id: str
    client_secret: str = Field(repr=False)
    expires_at: UtcDatetime | None


class PolicyOption(BaseModel):
    """只暴露已发布精确版本的可授权有限叶子路径。"""

    id: str
    name: str
    version: int
    allowed_output_paths: list[str]


class PolicyOptionPage(BaseModel):
    """策略选择目录，不包含bundle或原始schema。"""

    items: list[PolicyOption]
    total: int


class ApplicationClaims(BaseModel):
    """历史机器JWT结构，不再作为新应用认证的凭据。"""

    model_config = ConfigDict(extra="ignore")
    sub: str
    client_id: str
    credential_id: str
    jti: str
    scope: str
    authz_revision: StrictInt
    iat: StrictInt
    nbf: StrictInt
    exp: StrictInt


@dataclass(frozen=True, kw_only=True)
class ApplicationCredentialProof:
    """可信摘要绑定只用于应用认证复核，不包含可恢复秘密，也不进入HTTP响应。"""

    application_uid: str
    credential_uid: str
    token_hash: str = field(repr=False)


@dataclass(frozen=True, kw_only=True)
class ApplicationAccessContext:
    """认证层产生的长期凭据上下文，业务正文不能提交或覆盖。"""

    proof: ApplicationCredentialProof
    actor: Actor
    application_id: int
    credential_id: int
    budgets: ApplicationBudgets
    legacy_scopes: frozenset[str] = frozenset()

    @property
    def scopes(self) -> frozenset[str]:
        """简化协议固定两种内部业务能力；历史字段不再限制新请求。"""
        return frozenset(ApplicationScope)


class TokenResponse(BaseModel):
    """历史换票响应兼容类型，新HTTP入口不再签发该响应。"""

    access_token: str = Field(repr=False)
    token_type: Literal["Bearer"] = "Bearer"
    expires_in: int
    scope: str


class ExternalEvaluationCommand(ApplicationInput):
    """路径固定策略，正文只携带业务输入。"""

    request_id: EvaluationRequestId
    business_id: BusinessId
    subject_id: EvaluationSubjectId
    event_time: datetime
    data: dict[str, JsonValue]

    @field_validator("event_time")
    @classmethod
    def timezone_required(cls, value: datetime) -> datetime:
        """拒绝本地无时区时间。"""
        if value.tzinfo is None:
            raise ValueError("event_time必须包含时区")
        return value.astimezone(UTC)


class EvaluationSummary(BaseModel):
    """POST与列表均仅投影状态事实，不加载输入和完整结果。"""

    run_id: str
    request_id: str
    business_id: str | None
    policy_id: str
    policy_version: int
    status: str
    created_at: UtcDatetime
    completed_at: UtcDatetime | None
    deadline: UtcDatetime
    result_url: str


class EvaluationPage(BaseModel):
    """所有筛选和计数均限定同应用。"""

    items: list[EvaluationSummary]
    total: int


class ExternalError(BaseModel):
    """运行错误只公开稳定分类，不透传内部异常或SQL。"""

    code: str
    message: str


class ExternalEvaluationResult(EvaluationSummary):
    """本次请求追踪与固定运行事实分开，成功结果按字段交集重建。"""

    result: dict[str, JsonValue] | None
    error: ExternalError | None
    trace_id: str | None


class EvaluationQuery(ApplicationInput):
    """有界分页与合法过滤，不能填写租户或应用。"""

    policy_id: UUID | None = None
    business_id: BusinessId | None = None
    request_id: str | None = Field(default=None, min_length=1, max_length=120)
    status: RunStatus | None = None
    limit: Annotated[int, Field(ge=1, le=100)] = 25
    offset: Annotated[int, Field(ge=0, le=10000)] = 0
