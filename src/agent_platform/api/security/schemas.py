"""安全事件筛选的HTTP边界；相关参数由具名对象校验并转换。"""

from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from agent_platform.modules.audit.security import SecurityEventQuery
from agent_platform.modules.identity.constants import SecurityDefaults


class SecurityEventFilters(BaseModel):
    """精确筛选与分页，不接受任意payload或客户端租户搜索。"""

    model_config = ConfigDict(extra="forbid")

    limit: int = Field(default=SecurityDefaults.PAGE_SIZE, ge=1, le=SecurityDefaults.MAX_PAGE_SIZE)
    offset: int = Field(default=0, ge=0, le=SecurityDefaults.MAX_OFFSET)
    action: str | None = Field(default=None, max_length=80)
    outcome: Literal["success", "failure", "rejected"] | None = None
    actor_id: UUID | None = None
    application_id: UUID | None = None
    trace_id: str | None = Field(default=None, min_length=1, max_length=64)
    created_from: AwareDatetime | None = None
    created_to: AwareDatetime | None = None

    def to_query(self) -> SecurityEventQuery:
        """仅转换已校验的筛选值，可信身份仍由独立上下文注入。"""
        return SecurityEventQuery(
            limit=self.limit,
            offset=self.offset,
            action=self.action,
            outcome=self.outcome,
            actor_id=str(self.actor_id) if self.actor_id is not None else None,
            application_id=str(self.application_id) if self.application_id is not None else None,
            trace_id=self.trace_id,
            created_from=self.created_from,
            created_to=self.created_to,
        )
