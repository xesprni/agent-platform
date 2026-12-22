"""触发器管理和公开投影；客户端不能填写身份、秘密或任意执行脚本。"""
from typing import Final, Literal
from uuid import UUID

from pydantic import Field, field_validator

from agent_platform.shared.read_models import OrmResponse, UtcDatetime
from agent_platform.shared.schemas import StrictModel

TriggerKind = Literal["HTTP", "WEBSOCKET"]


class TriggerLimits:
    """入站WebSocket单进程容量、帧大小及会话读取预算。"""
    CAPACITY_WAIT_SECONDS: Final = 0.25
    SOCKETS: Final = 32
    AUTH_SECONDS: Final = 5
    IDLE_SECONDS: Final = 60
    MAX_MESSAGES: Final = 100
    AUTH_BYTES: Final = 1024


class CreateWorkflowTrigger(StrictModel):
    """绑定不可变；需要换Workflow或应用时创建新的实例，避免旧回执换归属。"""
    kind: TriggerKind
    operation_id: UUID
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=1000)
    policy_id: UUID
    application_id: UUID
    enabled: bool = False

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        """名称不能只有空白。"""
        if not value.strip():
            raise ValueError("实例名称不能为空")
        return value.strip()


class UpdateWorkflowTrigger(StrictModel):
    """编辑资料及启停必须匹配修订，不覆盖并发更新。"""
    expected_revision: int = Field(ge=1)
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=1000)
    enabled: bool

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        """与创建入口采用同一名称约束。"""
        return CreateWorkflowTrigger.valid_name(value)


class WorkflowTriggerView(OrmResponse):
    """仅投影公开配置和服务端计算的调用地址。"""
    id: str
    kind: TriggerKind
    name: str
    description: str
    policy_id: str
    policy_name: str
    application_id: str
    application_name: str
    enabled: bool
    revision: int
    endpoint: str
    created_at: UtcDatetime
    updated_at: UtcDatetime


class WorkflowTriggerPage(OrmResponse):
    """分页前过滤类别与租户。"""
    items: list[WorkflowTriggerView]
    total: int
