"""策略的跨HTTP/MCP只读投影，显式字段防止秘密泄漏。"""

from datetime import datetime

from agent_platform.modules.changes.checks import CheckRequirements
from agent_platform.modules.policies.business_domain import WorkflowBusinessDomain
from agent_platform.modules.policies.lifecycle import WorkflowStatus
from agent_platform.modules.policies.models import Policy
from agent_platform.shared.read_models import OrmResponse, UtcDatetime


class PolicyResponse(OrmResponse):
    """策略目录与当前发布指针。"""

    id: str
    name: str
    scenario: str
    business_domain: WorkflowBusinessDomain | None = None
    description: str
    paused: bool = False
    rollout_active: bool = False
    lifecycle_revision: int = 1
    status: WorkflowStatus = WorkflowStatus.UNPUBLISHED
    created_at: UtcDatetime
    active_version: int | None
    deleted_at: datetime | None = None
    check_requirements: CheckRequirements | None = None

    @classmethod
    def from_policy(cls, row: Policy) -> "PolicyResponse":
        """显式输出公开UID，不把数据库行键序列化到API。"""
        return cls(
            id=row.uid,
            name=row.name,
            scenario=row.scenario,
            business_domain=row.business_domain,
            description=row.description,
            active_version=row.active_version,
            rollout_active=row.rollout_publication_id is not None,
            paused=bool(row.paused),
            lifecycle_revision=row.lifecycle_revision or 1,
            status=WorkflowStatus.of(row),
            created_at=row.created_at,
            deleted_at=row.deleted_at,
            check_requirements=row.check_requirements,
        )
