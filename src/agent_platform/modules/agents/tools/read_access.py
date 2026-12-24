"""非秘密发现/回执工具的窄执行协作：固定配置、实时授权与幂等回执。"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final

from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.modules.agents.execution_policy import AgentExecutionPolicy
from agent_platform.modules.agents.models import AgentToolReceipt
from agent_platform.modules.agents.schemas import AgentConfig
from agent_platform.modules.agents.tool_contracts import ToolConfiguration
from agent_platform.modules.agents.tools.execution_access import (
    AgentToolAccess,
    ToolExecutionAccess,
    tool_configuration,
)
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.input_validation import InputValidation
from agent_platform.shared.json import check_size, digest


@dataclass(frozen=True, kw_only=True)
class ReadToolCall:
    """严格业务参数与可信固定配置分开，摘要固定原参数及有效资源交集。"""

    name: str
    arguments: BaseModel
    tool_call_id: str
    input_digest: str
    config: AgentConfig | ToolConfiguration


class ManagedReadToolAccess:
    """只共享执行约束，资源范围仍由各领域网关校验，不承载业务查询。"""

    MAX_CALL_ID_CHARS: Final = 160

    def __init__(self, settings: Settings, schemas: Mapping[str, type[BaseModel]],
                 permissions: Callable[[str], tuple[Permission, ...]], *,
                 access: ToolExecutionAccess | None = None) -> None:
        self.execution_access = access or AgentToolAccess()
        self.settings = settings
        self.schemas = schemas
        self.permissions = permissions

    def prepare(self, name: str, arguments: JsonObject, tool_call_id: str,
                claim: RunClaim, config: AgentConfig | ToolConfiguration) -> ReadToolCall:
        """调用方提供的配置只能收紧工具选择，不能替代父run固定正文扩权。"""
        config = tool_configuration(config)
        fixed = self.execution_access.fixed(claim)
        if name not in self.schemas or name not in fixed.tools.builtin or name not in config.tools.builtin:
            raise DomainError("TOOL_NOT_ALLOWED", "当前 Profile 未开放此工具", 403)
        # 可信工厂通常传同一配置；直接服务调用仍只接受交集，不能用传宽对象扩权。
        fixed.permissions.connection_ids = [
            identifier for identifier in fixed.permissions.connection_ids
            if identifier in config.permissions.connection_ids
        ]
        requested_bindings = {
            (binding.connection_id, binding.revision) for binding in config.tools.database_connections
        }
        fixed.tools.database_connections = [
            binding for binding in fixed.tools.database_connections
            if (binding.connection_id, binding.revision) in requested_bindings
        ]
        AgentExecutionPolicy.require(claim, name)
        if not tool_call_id or len(tool_call_id) > self.MAX_CALL_ID_CHARS:
            raise DomainError("INVALID_TOOL_CALL_ID", "工具调用标识缺失或过长")
        InputValidation.check_size(arguments, self.settings.payload_max_bytes)
        try:
            parsed = self.schemas[name].model_validate(arguments)
        except ValidationError as error:
            raise InputValidation.rejected(error, message="工具参数不符合 schema") from None
        return ReadToolCall(name=name, arguments=parsed, tool_call_id=tool_call_id,
            input_digest=digest({"name": name, "arguments": arguments, "scope": {
                "connection_ids": sorted(fixed.permissions.connection_ids),
                "database_connections": sorted((binding.connection_id, binding.revision)
                    for binding in fixed.tools.database_connections),
            }}), config=fixed)

    async def authorize(self, session: AsyncSession, call: ReadToolCall, claim: RunClaim) -> Actor:
        """回执命中前亦需有效父fence、实时身份权限交集及Profile/线程归属。"""
        from agent_platform.modules.bots.repository import lock_claim

        await lock_claim(session, claim)
        await RunService.assert_fenced(session, claim)
        actor = await self.execution_access.authorize(session, claim)
        for permission in self.permissions(call.name):
            actor.require(permission)
        return actor

    @staticmethod
    async def receipt(session: AsyncSession, call: ReadToolCall, claim: RunClaim) -> JsonObject | None:
        row = await session.scalar(select(AgentToolReceipt).where(
            AgentToolReceipt.run_id == claim.internal_id,
            AgentToolReceipt.tool_call_id == call.tool_call_id,
        ))
        if row is not None and row.input_digest != call.input_digest:
            raise DomainError("TOOL_IDEMPOTENCY_CONFLICT", "同一工具调用标识已绑定不同输入", 409)
        return row.result if row is not None else None

    async def save(self, session: AsyncSession, call: ReadToolCall, claim: RunClaim,
                   result: JsonObject) -> None:
        """由调用者短事务统一提交；连接测试预留后只更新同摘要回执。"""
        check_size(result, self.settings.payload_max_bytes)
        row = await session.scalar(select(AgentToolReceipt).where(
            AgentToolReceipt.run_id == claim.internal_id,
            AgentToolReceipt.tool_call_id == call.tool_call_id,
        ))
        if row is None:
            session.add(AgentToolReceipt(run_id=claim.internal_id, tool_call_id=call.tool_call_id,
                                        input_digest=call.input_digest, result=result))
        else:
            if row.input_digest != call.input_digest:
                raise DomainError("TOOL_IDEMPOTENCY_CONFLICT", "同一工具调用标识已绑定不同输入", 409)
            row.result = result
        await session.flush()
