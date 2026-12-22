"""连接测试应用服务：准备、事务外探测、实时复核，不泄漏受控凭据。"""

from dataclasses import dataclass, field
from typing import Literal

from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.modules.connections.probe import probe_connection
from agent_platform.modules.connections.schemas import CredentialInput, TestConnectionDraftCommand
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.schemas import ConnectionSnapshot, StrictModel
from agent_platform.shared.contracts import DomainError


class ConnectionInspectionQuery(StrictModel):
    """HTTP省略修订时固定当前修订；Agent入口要求显式修订。"""

    connection_id: str = Field(min_length=1, max_length=36)
    revision: int | None = Field(default=None, ge=1)


@dataclass(frozen=True, kw_only=True)
class PreparedConnectionInspection:
    """仅服务端内部使用，禁止序列化或记录；凭据不进入repr。"""

    tenant_id: str
    snapshot: ConnectionSnapshot
    credential_generation: int
    credential: CredentialInput = field(repr=False)


class ConnectionProbeResult(StrictModel):
    """仅明确完成的真实探测可返回PASSED。"""

    status: Literal["PASSED"]
    elapsed_ms: float


class ConnectionInspectionService:
    """不拥有事务；调用方在prepare后释放会话，再执行probe和新事务verify。"""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.connections = ConnectionService(session, settings)

    @staticmethod
    async def probe_draft(
        command: TestConnectionDraftCommand, actor: Actor, *, trusted_ca_dir: str | None = None,
        allowed_hosts: tuple[str, ...] | list[str] = (),
    ) -> ConnectionProbeResult:
        """管理员测试未保存草稿；无ORM/秘密写入，沿用同一有界探针和脱敏错误。"""
        actor.require(Permission.CONNECTION_MANAGE)
        result = await probe_connection(
            command.snapshot(), command.credential,
            trusted_ca_dir=trusted_ca_dir, allowed_hosts=allowed_hosts,
        )
        return ConnectionProbeResult.model_validate(result)

    async def prepare(
        self, query: ConnectionInspectionQuery, actor: Actor
    ) -> PreparedConnectionInspection:
        """校验管理能力、租户及实时状态，固定公开修订和当前凭据代次。"""
        actor.require(Permission.CONNECTION_MANAGE)
        row = await self.connections.get(query.connection_id, actor)
        snapshot = await self.connections.snapshot(
            row.uid, query.revision or row.active_revision, actor
        )
        credential, generation = await self.connections.resolve_credentials(
            snapshot, actor.tenant_id
        )
        return PreparedConnectionInspection(
            tenant_id=actor.tenant_id,
            snapshot=snapshot,
            credential_generation=generation,
            credential=credential,
        )

    @staticmethod
    async def probe(
        prepared: PreparedConnectionInspection,
        *,
        timeout_seconds: float | None = None,
        trusted_ca_dir: str | None = None,
        allowed_hosts: tuple[str, ...] | list[str] = (),
    ) -> ConnectionProbeResult:
        """只使用已准备快照，无ORM I/O；总预算覆盖创建、探测和有界清理。"""
        result = await probe_connection(
            prepared.snapshot, prepared.credential,
            timeout_seconds=timeout_seconds, trusted_ca_dir=trusted_ca_dir,
            allowed_hosts=allowed_hosts,
        )
        return ConnectionProbeResult.model_validate(result)

    async def verify(self, prepared: PreparedConnectionInspection, actor: Actor) -> None:
        """新事务复核状态/代次，轮换期间的旧探测不能报告当前成功。"""
        actor.require(Permission.CONNECTION_MANAGE)
        if prepared.tenant_id != actor.tenant_id:
            raise DomainError("CONNECTION_NOT_FOUND", "连接不存在", 404)
        # 最终行锁读取刷新identity map，避免同Session预读掩盖撤权。
        row = await self.connections.get(prepared.snapshot.id, actor, lock=True)
        actual = await self.connections.snapshot(row.uid, prepared.snapshot.revision, actor)
        _, generation = await self.connections.resolve_credentials(actual, actor.tenant_id)
        if actual != prepared.snapshot or generation != prepared.credential_generation:
            raise DomainError("CONNECTION_TEST_CHANGED", "连接或凭据已变化，请重新测试", 409)
