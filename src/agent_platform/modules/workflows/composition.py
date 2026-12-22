"""Workflow 入口只读投影；配置仍归触发器模块管理，不复制身份、地址或凭据。"""

from typing import Final, Literal

from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.kafka_triggers.models import KafkaTrigger
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.schedules.models import Schedule
from agent_platform.modules.workflow_triggers.models import WorkflowTrigger
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.schemas import StrictModel


class WorkflowEntry(StrictModel):
    """画布展示的已绑定入口，仅包含公开身份、名称及启停事实。"""

    id: str
    kind: Literal["schedule", "kafka", "http", "websocket"]
    name: str
    enabled: bool


class WorkflowEntries(StrictModel):
    """按入口类型限制返回量；完整管理目录由独立模块提供。"""

    items: list[WorkflowEntry] = Field(default_factory=list)
    total: int


class WorkflowCompositionReader:
    """有界ORM投影，固定四组查询，无逐行远端查询或业务写入。"""

    PER_KIND_LIMIT: Final = 20

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def entries(self, policy_id: str, actor: Actor) -> WorkflowEntries:
        """先验证本租户Workflow，再读取绑定；不返回运行参数或外部秘密。"""
        actor.require(Permission.READ)
        policy = await self.session.scalar(
            select(Policy.id).where(
                Policy.uid == parse_public_uid(policy_id),
                Policy.tenant_id == actor.tenant_id,
            )
        )
        if policy is None:
            raise DomainError("POLICY_NOT_FOUND", "Workflow不存在", 404)
        result: list[WorkflowEntry] = []
        total = 0
        for kind, model, binding in (
            (
                "schedule",
                Schedule,
                Schedule.definition["parameters"]["policy_id"].as_string() == policy_id,
            ),
            ("kafka", KafkaTrigger, KafkaTrigger.policy_id == policy),
            (
                "http",
                WorkflowTrigger,
                (WorkflowTrigger.policy_id == policy) & (WorkflowTrigger.kind == "HTTP"),
            ),
            (
                "websocket",
                WorkflowTrigger,
                (WorkflowTrigger.policy_id == policy) & (WorkflowTrigger.kind == "WEBSOCKET"),
            ),
        ):
            predicates = [model.tenant_id == actor.tenant_id, binding]
            total += (
                await self.session.scalar(
                    select(func.count()).select_from(model).where(*predicates)
                )
                or 0
            )
            rows = (
                await self.session.execute(
                    select(model.uid, model.name, model.enabled)
                    .where(*predicates)
                    .order_by(model.id.desc())
                    .limit(self.PER_KIND_LIMIT)
                )
            ).all()
            result.extend(
                WorkflowEntry(id=row.uid, kind=kind, name=row.name, enabled=row.enabled)
                for row in rows
            )
        return WorkflowEntries(items=result, total=total)
