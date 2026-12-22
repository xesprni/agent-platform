"""Agent连接发现和显式测试：固定范围、非秘密投影及事务外网络探测。"""

import asyncio
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, aware, database_now
from agent_platform.modules.agents.models import AgentRun
from agent_platform.modules.agents.schemas import AgentConfig
from agent_platform.modules.agents.tool_contracts import ToolConfiguration
from agent_platform.modules.agents.tools.execution_access import (
    ToolExecutionAccess,
)
from agent_platform.modules.agents.tools.read_access import ManagedReadToolAccess, ReadToolCall
from agent_platform.modules.connections.directory import (
    ConnectionDetailQuery,
    ConnectionDirectoryEntry,
    ConnectionDirectoryLimits,
    ConnectionDirectoryPage,
    ConnectionDirectoryQuery,
    ConnectionDirectoryReader,
    ConnectionDirectoryScope,
)
from agent_platform.modules.connections.doris_schemas import DatabaseExecutionBinding
from agent_platform.modules.connections.inspection import (
    ConnectionInspectionQuery,
    ConnectionInspectionService,
    PreparedConnectionInspection,
)
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.schemas import JsonObject, StrictModel
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.shared.contracts import DomainError, InputRejectedError, ToolFeedbackError
from agent_platform.shared.json import check_size


class ConnectionToolNames:
    """连接管理工具与数据库账号执行为不同能力。"""

    LIST: Final = "connections.list"
    GET: Final = "connections.get"
    TEST: Final = "connections.test"


class ListConnectionsInput(StrictModel):
    """默认目录排除软删，可信连接范围不属于模型输入。"""

    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=ConnectionDirectoryLimits.DEFAULT_PAGE, ge=1,
                       le=ConnectionDirectoryLimits.MAX_PAGE)


class TestConnectionInput(ConnectionDetailQuery):
    """源端探测必须显式固定公开修订，不能跟随latest。"""

    revision: int = Field(ge=1)


CONNECTION_TOOL_SCHEMAS: dict[str, type[BaseModel]] = {
    ConnectionToolNames.LIST: ListConnectionsInput,
    ConnectionToolNames.GET: ConnectionDetailQuery,
    ConnectionToolNames.TEST: TestConnectionInput,
}
CONNECTION_TOOL_DESCRIPTIONS = {
    ConnectionToolNames.LIST: "分页发现可见连接的非秘密配置与本轮固定数据库账号绑定标记；仅目录可见不等于已绑定，发现不授予执行能力",
    ConnectionToolNames.GET: "读取可见连接当前或精确修订的公开定义及本轮固定数据库账号绑定标记，不返回凭据",
    ConnectionToolNames.TEST: "显式固定修订进行有界真实连通测试，需connection.manage；成功只代表本次探测，不代表业务查询通过",
}


class ConnectionToolPermissions:
    """发现用READ，真实探测还需要原连接管理权限。"""

    @staticmethod
    def required(name: str) -> tuple[Permission, ...]:
        return (Permission.READ,
                *((Permission.CONNECTION_MANAGE,) if name == ConnectionToolNames.TEST else ()))


class ConnectionTestReceiptState(StrEnum):
    """中途恢复不能把预留当成成功，也不重复同一个网络观察。"""

    PENDING = "PENDING"
    FAILED = "FAILED"


@dataclass(frozen=True, kw_only=True)
class ConnectionProbeReservation:
    """父期限换算为单调deadline；None不额外收紧探针自身的有限时限。"""

    prepared: PreparedConnectionInspection
    monotonic_deadline: float | None


class AgentConnectionGateway:
    """只适配发现和测试，不允许模型创建地址、解析凭据或修改连接。"""

    def __init__(self, database: Database, settings: Settings, *, access: ToolExecutionAccess | None = None) -> None:
        self.database = database
        self.settings = settings
        self.access = ManagedReadToolAccess(settings, CONNECTION_TOOL_SCHEMAS,
                                           ConnectionToolPermissions.required, access=access)

    async def run(self, name: str, arguments: JsonObject, tool_call_id: str,
                  claim: RunClaim, config: AgentConfig | ToolConfiguration) -> JsonObject:
        """每次读取/命中回执都复核授权；测试不持有业务事务等待源端。"""
        call = self.access.prepare(name, arguments, tool_call_id, claim, config)
        if isinstance(call.arguments, TestConnectionInput):
            return await self._test(call, claim)
        async with self.database.sessions.begin() as session:
            actor = await self._authorize(session, call, claim)
            cached = await self.access.receipt(session, call, claim)
            if cached is not None:
                return self._directory_projection(cached, call)
            reader = ConnectionDirectoryReader(session)
            scope = ConnectionDirectoryScope(selected_ids=tuple(call.config.permissions.connection_ids))
            if isinstance(call.arguments, ListConnectionsInput):
                result = (await reader.list(ConnectionDirectoryQuery(
                    offset=call.arguments.offset, limit=call.arguments.limit,
                ), actor, scope=scope)).model_dump(mode="json")
            elif isinstance(call.arguments, ConnectionDetailQuery):
                try:
                    result = (await reader.get(call.arguments, actor, scope=scope)).model_dump(mode="json")
                except DomainError as error:
                    if error.code != "CONNECTION_NOT_FOUND":
                        raise
                    raise InputRejectedError(error.code, error.message, error.status_code, correction=(
                        "本次只读查询未找到连接。请从当前授权连接目录核对 connection_id；"
                        "目录可见不等于数据库执行已绑定，不要改用未授权连接。"
                    )) from error
            else:
                raise DomainError("TOOL_NOT_ALLOWED", "连接工具未实现", 403)
            await self._authorize(session, call, claim)
            # 回执继续保存原始严格目录，返回标记由固定运行配置派生；不改写历史证据。
            await self.access.save(session, call, claim, result)
            return self._directory_projection(result, call)

    def _directory_projection(self, value: JsonObject, call: ReadToolCall) -> JsonObject:
        """旧/新回执均先按公共目录严格校验，再附加Agent专用固定绑定说明。

        目录可见与数据库账号绑定是不同事实；绑定标记不代表实时权限、连接
        可用或执行工具已启用。这里只读当前调用与父运行的固定配置交集，不修改
        原目录JSON、连接修订或已保存工具回执。
        """
        bindings = {binding.connection_id: binding for binding in call.config.tools.database_connections}
        if isinstance(call.arguments, ListConnectionsInput):
            page = ConnectionDirectoryPage.model_validate(value)
            if any(item.id not in call.config.permissions.connection_ids for item in page.items):
                raise DomainError("CONNECTION_SCOPE_FORBIDDEN", "原目录回执超出当前收紧范围", 403)
            result: JsonObject = {"items": [self._project_entry(item, bindings.get(item.id))
                                            for item in page.items], "total": page.total}
        else:
            entry = ConnectionDirectoryEntry.model_validate(value)
            result = self._project_entry(entry, bindings.get(entry.id))
        check_size(result, self.settings.payload_max_bytes)
        return result

    @staticmethod
    def _project_entry(entry: ConnectionDirectoryEntry, binding: DatabaseExecutionBinding | None) -> JsonObject:
        """revision只描述绑定版本，不能用目录的当前revision推断已绑定版本。"""
        return {
            **entry.model_dump(mode="json"),
            "database_execution_binding": {
                "bound_in_run": binding is not None,
                "revision": binding.revision if binding is not None else None,
                "notice": "仅表示本次运行固定绑定；目录可见不等于已绑定，执行仍需工具启用及实时授权。",
            },
        }

    async def _authorize(self, session: AsyncSession, call: ReadToolCall, claim: RunClaim) -> Actor:
        actor = await self.access.authorize(session, call, claim)
        if (isinstance(call.arguments, ConnectionDetailQuery)
                and call.arguments.connection_id not in call.config.permissions.connection_ids):
            raise DomainError("CONNECTION_SCOPE_FORBIDDEN", "连接不在当前 Profile 授权范围", 403)
        return actor

    async def _revalidate_test_target(self, session: AsyncSession, call: ReadToolCall, actor: Actor) -> None:
        """已有回执及探测后的目标核验不转成输入拒绝，不能声称源端未执行。"""
        if isinstance(call.arguments, TestConnectionInput):
            await ConnectionService(session, self.settings).snapshot(
                call.arguments.connection_id, call.arguments.revision, actor,
            )

    async def _test(self, call: ReadToolCall, claim: RunClaim) -> JsonObject:
        arguments = call.arguments
        if not isinstance(arguments, TestConnectionInput):
            raise InputRejectedError("INVALID_TOOL_ARGUMENTS", "连接测试缺少固定修订")
        async with self.database.sessions.begin() as session:
            actor = await self._authorize(session, call, claim)
            cached = await self.access.receipt(session, call, claim)
            if cached is not None:
                await self._revalidate_test_target(session, call, actor)
                return self._test_receipt(cached)
            service = ConnectionInspectionService(session, self.settings)
            try:
                prepared = await service.prepare(ConnectionInspectionQuery(
                    connection_id=arguments.connection_id, revision=arguments.revision,
                ), actor)
            except DomainError as error:
                if error.code != "CONNECTION_REVISION_NOT_FOUND":
                    raise
                raise InputRejectedError(error.code, error.message, error.status_code, correction=(
                    "本次连接测试尚未发送探测。请读取授权连接目录并指定实际存在的精确修订；"
                    "不要自动改用最新修订或重发此前已受理的探测。"
                )) from error
            now = aware(await database_now(session))
            parent = await session.get(Run, claim.internal_id)
            extension = await session.get(AgentRun, claim.internal_id)
            if parent is None:
                raise DomainError("STALE_ATTEMPT", "父运行不存在", 409)
            deadlines = [aware(value) for value in (
                parent.deadline, extension.budget_deadline if extension is not None else None
            ) if value is not None]
            remaining = (min(deadlines) - now).total_seconds() if deadlines else None
            if remaining is not None and remaining <= 0:
                raise DomainError("AGENT_TIME_BUDGET", "Agent执行时间预算已耗尽", 409)
            reservation = ConnectionProbeReservation(prepared=prepared,
                monotonic_deadline=asyncio.get_running_loop().time() + remaining if remaining is not None else None)
            await self.access.save(session, call, claim, {
                "receipt_status": ConnectionTestReceiptState.PENDING,
            })
        # 业务会话已经释放。取消保留PENDING事实，不能包装成成功或重新发送同call。
        try:
            result = await ConnectionInspectionService.probe(reservation.prepared,
                timeout_seconds=(reservation.monotonic_deadline - asyncio.get_running_loop().time()
                                 if reservation.monotonic_deadline is not None else None),
                trusted_ca_dir=self.settings.trusted_ca_dir,
                allowed_hosts=self.settings.outbound_host_allowlist)
            async with self.database.sessions.begin() as session:
                actor = await self._authorize(session, call, claim)
                await self._revalidate_test_target(session, call, actor)
                await ConnectionInspectionService(session, self.settings).verify(reservation.prepared, actor)
                response: JsonObject = {
                    **result.model_dump(mode="json"),
                    "connection_id": prepared.snapshot.id,
                    "connection_revision": prepared.snapshot.revision,
                    "observed_credential_generation": prepared.credential_generation,
                    "observed_at": aware(await database_now(session)).isoformat(),
                }
                await self.access.save(session, call, claim, response)
                return response
        except DomainError as error:
            saved = await self._save_failure(call, claim, error)
            if not saved and isinstance(error, ToolFeedbackError):
                raise DomainError(error.code, "连接探测失败且未能确认失败回执或当前授权，请核验原调用", error.status_code) from error
            raise

    async def _save_failure(self, call: ReadToolCall, claim: RunClaim, error: DomainError) -> bool:
        """只在仍有权的父运行保存受控失败；撤权/终止后不补写成功。"""
        try:
            async with self.database.sessions.begin() as session:
                actor = await self._authorize(session, call, claim)
                await self._revalidate_test_target(session, call, actor)
                await self.access.save(session, call, claim, {
                    "receipt_status": ConnectionTestReceiptState.FAILED,
                    "error_code": error.code, "message": error.message,
                    "status_code": error.status_code,
                    "confirmed_probe_failure": isinstance(error, ToolFeedbackError),
                })
        except DomainError:
            # PENDING没有确认失败；调用方不得把授权或保存失败降级为模型反馈。
            return False
        return True

    @staticmethod
    def _test_receipt(value: JsonObject) -> JsonObject:
        if value.get("receipt_status") == ConnectionTestReceiptState.PENDING:
            raise DomainError("CONNECTION_TEST_PENDING", "此调用未完成确认，请勿将其视为成功", 409)
        if value.get("receipt_status") == ConnectionTestReceiptState.FAILED:
            code, message, status = value.get("error_code"), value.get("message"), value.get("status_code")
            if isinstance(code, str) and isinstance(message, str) and isinstance(status, int):
                if value.get("confirmed_probe_failure") is True:
                    raise ToolFeedbackError(code, message, status)
                raise DomainError(code, message, status)
            raise DomainError("CONNECTION_TEST_FAILED", "原连接测试失败", 502)
        return value
