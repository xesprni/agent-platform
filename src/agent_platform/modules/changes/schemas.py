"""策略管理输入契约，所有变更携带显式乐观锁。"""

from typing import Any, Self

from pydantic import (
    BaseModel,
    Field,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)

from agent_platform.modules.changes.checks import CheckEvidence, CheckRequirements
from agent_platform.modules.policies.business_domain import WorkflowBusinessDomain
from agent_platform.modules.runs.business_identity import BusinessId

_SAMPLE_BUSINESS_ID = TypeAdapter(BusinessId)


class CreatePolicyCommand(BaseModel):
    """业务域可复用；未传执行场景码时为新流程生成独立标识。"""

    name: str = Field(min_length=1, max_length=160)
    business_domain: WorkflowBusinessDomain | None = None
    scenario: str | None = Field(default=None, min_length=1, max_length=120, pattern=r"^[A-Za-z0-9_.-]+$")
    description: str = Field(default="", max_length=4000)
    check_requirements: CheckRequirements = Field(default_factory=CheckRequirements)

    @model_validator(mode="after")
    def require_domain_or_scenario(self) -> Self:
        """支持按业务域创建新流程以及旧客户端显式提交场景码。"""
        if self.business_domain is None and self.scenario is None:
            raise ValueError("请选择业务域或提供执行场景码")
        return self

    @field_validator("check_requirements")
    @classmethod
    def validate_new_sample_inputs(cls, requirements: CheckRequirements) -> CheckRequirements:
        """新样例按模拟运行的编号约束校验；历史门禁仍能用原模型读取与维护。"""
        for sample in requirements.fixed_samples:
            try:
                _SAMPLE_BUSINESS_ID.validate_python(sample.inputs.get("business_id"))
            except ValidationError:
                raise ValueError(f"固定样例 {sample.id} 的 inputs 必须包含有效 business_id") from None
        return requirements


class DeletePolicyCommand(BaseModel):
    """确认删除只保护所见生效指针；null必须显式提供，不伪造策略revision。"""

    expected_active_version: int | None = Field(ge=1)
    reason: str = Field(min_length=5, max_length=2000)


class RestorePolicyCommand(BaseModel):
    """恢复软删策略时携带所见生效版本，避免旧页面覆盖后续发布事实。"""

    expected_active_version: int | None = Field(ge=1)
    reason: str = Field(min_length=5, max_length=2000)


class CreateChangeCommand(BaseModel):
    """创建候选时明确基线；None 表示首次发布。"""

    bundle: dict[str, Any]
    base_version: int | None = Field(default=None, ge=1)


class RevisionCommand(BaseModel):
    """CAS 冲突时调用方必须重新读取，不静默覆盖。"""

    expected_revision: int = Field(ge=1)


class SaveChangeCommand(RevisionCommand):
    """保存完整候选包，检查/审批失效。"""

    bundle: dict[str, Any]


class PublishCommand(BaseModel):
    """重试使用相同 key，跨操作复用返回冲突。"""

    idempotency_key: str = Field(min_length=1, max_length=120)


class RollbackCommand(PublishCommand):
    """只回到已审核版本；必须提供当前版本及原因。"""

    target_version: int = Field(ge=1)
    expected_version: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=2000)


class SimulationCommand(BaseModel):
    """模拟输入与草稿 revision；不能进入线上发布事实。"""

    expected_revision: int = Field(ge=1)
    business_id: BusinessId
    inputs: dict[str, Any]


class CheckCommand(RevisionCommand, CheckEvidence):
    """校验输入携带运行证据引用，不接受客户端传来的 passed/report。"""


class RejectCommand(RevisionCommand):
    """人工拒绝必须说明原因，拒绝后新 revision 重新检查。"""

    reason: str = Field(min_length=1, max_length=2000)
