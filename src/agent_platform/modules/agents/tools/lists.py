"""Agent 名单网关：固定范围、实时授权、短事务与原子副作用回执。

名单值与匹配规则由 ListService 统一验证；网关不访问 Redis，持有父运行锁时
只执行有界 ORM 操作，名单变更、审计和工具回执在同一事务中提交。
"""

from dataclasses import dataclass
from typing import Final

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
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
from agent_platform.modules.lists.contracts import (
    CreateListCommand,
    CreateListEntryCommand,
    DeleteListCommand,
    DeleteListEntryCommand,
    ListEntryQuery,
    ListErrorCode,
    ListModel,
    ListQuery,
    MatchListQuery,
    UpdateListCommand,
    UpdateListEntryCommand,
)
from agent_platform.modules.lists.service import ListService
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError, InputRejectedError
from agent_platform.shared.input_validation import InputValidation
from agent_platform.shared.json import check_size, digest


class ListToolNames:
    """稳定业务名称；SDK 名称仍由统一目录映射。"""

    LIST: Final = "lists.list"
    GET: Final = "lists.get"
    CREATE: Final = "lists.create"
    UPDATE: Final = "lists.update"
    DELETE: Final = "lists.delete"
    ENTRIES_LIST: Final = "lists.entries.list"
    ENTRIES_GET: Final = "lists.entries.get"
    ENTRIES_CREATE: Final = "lists.entries.create"
    ENTRIES_UPDATE: Final = "lists.entries.update"
    ENTRIES_DELETE: Final = "lists.entries.delete"
    MATCH: Final = "lists.match"


class ListTargetInput(ListModel):
    """名单目标始终在当前可信租户与固定 Profile 范围中解析。"""

    list_id: str = Field(min_length=1, max_length=36)


class GetListInput(ListTargetInput):
    """可按精确修订发现字段定义；省略修订读取当前定义。"""

    revision: int | None = Field(default=None, ge=1)


class UpdateListInput(UpdateListCommand, ListTargetInput):
    """保存名单修订，沿用公共应用命令校验。"""


class DeleteListInput(DeleteListCommand, ListTargetInput):
    """删除名单必须声明所见修订。"""


class ListEntriesInput(ListEntryQuery, ListTargetInput):
    """有界读取当前名单成员，不能通过分页访问另一名单。"""


class ListEntryTargetInput(ListTargetInput):
    """成员标识与名单标识必须同时匹配。"""

    entry_id: str = Field(min_length=1, max_length=36)


class CreateListEntryInput(CreateListEntryCommand, ListTargetInput):
    """按公共字段 schema 新增成员。"""


class UpdateListEntryInput(UpdateListEntryCommand, ListEntryTargetInput):
    """成员更新沿用公共 CAS 和字段校验。"""


class DeleteListEntryInput(DeleteListEntryCommand, ListEntryTargetInput):
    """成员软删除与工具回执原子提交。"""


class MatchListInput(ListTargetInput):
    """模型只提交匹配字段，契约来自服务端名单定义。"""

    values: JsonObject


LIST_TOOL_SCHEMAS: dict[str, type[BaseModel]] = {
    ListToolNames.LIST: ListQuery,
    ListToolNames.GET: GetListInput,
    ListToolNames.CREATE: CreateListCommand,
    ListToolNames.UPDATE: UpdateListInput,
    ListToolNames.DELETE: DeleteListInput,
    ListToolNames.ENTRIES_LIST: ListEntriesInput,
    ListToolNames.ENTRIES_GET: ListEntryTargetInput,
    ListToolNames.ENTRIES_CREATE: CreateListEntryInput,
    ListToolNames.ENTRIES_UPDATE: UpdateListEntryInput,
    ListToolNames.ENTRIES_DELETE: DeleteListEntryInput,
    ListToolNames.MATCH: MatchListInput,
}

LIST_TOOL_DESCRIPTIONS: dict[str, str] = {
    ListToolNames.LIST: "分页发现授权范围内的黑白名单",
    ListToolNames.GET: "读取名单及自定义字段、联合匹配键或精确定义修订",
    ListToolNames.CREATE: "创建名单与字段定义；仅显式当前租户范围允许新建，保存即时生效",
    ListToolNames.UPDATE: "按期望修订修改名单、字段或启停，保存即时生效并留存审计",
    ListToolNames.DELETE: "按期望修订软删除名单，保留历史证据与审计",
    ListToolNames.ENTRIES_LIST: "分页查询名单成员及有效期",
    ListToolNames.ENTRIES_GET: "读取指定名单成员的字段值与修订",
    ListToolNames.ENTRIES_CREATE: "按名单自定义字段新增成员，保存即时生效并留存审计",
    ListToolNames.ENTRIES_UPDATE: "按成员期望修订修改值、原因或有效期，保存即时生效",
    ListToolNames.ENTRIES_DELETE: "按成员期望修订软删除，保留历史证据与审计",
    ListToolNames.MATCH: "按全部匹配字段执行精确联合查询；未命中是正常结果，不自动决定放行或拒绝",
}


class ListToolPermissions:
    """元数据、原文和修改能力独立，目录与执行复用同一声明。"""

    MUTATING: Final = frozenset(
        {
            ListToolNames.CREATE,
            ListToolNames.UPDATE,
            ListToolNames.DELETE,
            ListToolNames.ENTRIES_CREATE,
            ListToolNames.ENTRIES_UPDATE,
            ListToolNames.ENTRIES_DELETE,
        }
    )
    DATA_TOOLS: Final = frozenset(
        name for name in LIST_TOOL_SCHEMAS
        if name.startswith("lists.entries.") or name == ListToolNames.MATCH
    )

    @classmethod
    def required(cls, name: str) -> tuple[Permission, ...]:
        """返回真实执行所需权限，不以目录 available 替代服务检查。"""
        return (
            Permission.READ,
            *((Permission.DATA_READ,) if name in cls.DATA_TOOLS else ()),
            *((Permission.EDIT,) if name in cls.MUTATING else ()),
        )


@dataclass(frozen=True, kw_only=True)
class ListToolCall:
    """调用参数与可信执行上下文分开，摘要绑定原始参数。"""

    name: str
    arguments: BaseModel
    tool_call_id: str
    input_digest: str
    config: AgentConfig | ToolConfiguration


class AgentListGateway:
    """受父运行锁保护的名单工具，不创建第二套名单业务实现。"""

    MAX_TOOL_CALL_ID_CHARS: Final = 160
    # 仅包围新调用的名单用例；固定权限、回执和后置授权不在此转换范围。
    MISSING_TARGET_CODES: Final = frozenset({
        ListErrorCode.NOT_FOUND, ListErrorCode.REVISION_NOT_FOUND, ListErrorCode.ENTRY_NOT_FOUND,
    })

    def __init__(self, database: Database, settings: Settings, *, access: ToolExecutionAccess | None = None) -> None:
        self.execution_access = access or AgentToolAccess()
        self.database = database
        self.settings = settings

    async def run(
        self, name: str, arguments: JsonObject, tool_call_id: str,
        claim: RunClaim, config: AgentConfig | ToolConfiguration,
    ) -> JsonObject:
        """每次调用与回执复用均重新授权；失败使本次副作用和回执共同回滚。"""
        config = tool_configuration(config)
        fixed = self.execution_access.fixed(claim)
        if name not in LIST_TOOL_SCHEMAS or name not in fixed.tools.builtin or name not in config.tools.builtin:
            raise DomainError("TOOL_NOT_ALLOWED", "当前 Profile 未开放此名单工具", 403)
        AgentExecutionPolicy.require(claim, name)
        if not tool_call_id or len(tool_call_id) > self.MAX_TOOL_CALL_ID_CHARS:
            raise DomainError("INVALID_TOOL_CALL_ID", "工具调用标识缺失或过长")
        InputValidation.check_size(arguments, self.settings.payload_max_bytes)
        try:
            parsed = LIST_TOOL_SCHEMAS[name].model_validate(arguments)
        except ValidationError as error:
            raise InputValidation.rejected(error, message="名单工具参数不符合 schema") from None
        call = ListToolCall(name=name, arguments=parsed, tool_call_id=tool_call_id,
                            input_digest=digest({"name": name, "arguments": arguments}), config=fixed)
        async with self.database.sessions.begin() as session:
            actor = await self._authorize(session, call, claim)
            receipt = await session.scalar(select(AgentToolReceipt).where(
                AgentToolReceipt.run_id == claim.internal_id,
                AgentToolReceipt.tool_call_id == tool_call_id,
            ))
            if receipt is not None:
                if receipt.input_digest != call.input_digest:
                    raise DomainError("TOOL_IDEMPOTENCY_CONFLICT", "同一工具调用标识已绑定不同输入", 409)
                return receipt.result
            try:
                result = await self._execute(ListService(session, autocommit=False), call, actor)
            except DomainError as error:
                if error.code not in self.MISSING_TARGET_CODES or not isinstance(call.arguments, ListTargetInput):
                    raise
                if error.code == ListErrorCode.REVISION_NOT_FOUND and not (
                    isinstance(call.arguments, GetListInput) and call.arguments.revision is not None
                ):
                    raise
                raise InputRejectedError(error.code, error.message, error.status_code, correction=(
                    "本次名单操作未提交。先从授权名单或成员目录核对目标及精确修订，再发起新的调用；"
                    "不要重做此前已成功操作，也不要扩大授权范围。"
                )) from error
            check_size(result, self.settings.payload_max_bytes)
            await self._authorize(session, call, claim)
            session.add(AgentToolReceipt(run_id=claim.internal_id, tool_call_id=tool_call_id,
                                        input_digest=call.input_digest, result=result))
            await session.flush()
            return result

    async def _authorize(self, session: AsyncSession, call: ListToolCall, claim: RunClaim) -> Actor:
        """固定范围只限制资源，不携带或替代模型不可填写的可信租户。"""
        from agent_platform.modules.bots.repository import lock_claim

        await lock_claim(session, claim)
        await RunService.fenced(session, claim)
        actor = await self.execution_access.authorize(session, claim)
        for permission in ListToolPermissions.required(call.name):
            actor.require(permission)
        scope = call.config.permissions.list_scope
        if call.name == ListToolNames.CREATE and scope.mode != "tenant":
            raise DomainError("LIST_SCOPE_FORBIDDEN", "新建名单需要明确授予当前租户名单范围", 403)
        if isinstance(call.arguments, ListTargetInput) and not scope.permits(call.arguments.list_id):
            raise DomainError("LIST_SCOPE_FORBIDDEN", "名单不在当前 Profile 的授权范围", 403)
        return actor

    @staticmethod
    async def _execute(service: ListService, call: ListToolCall, actor: Actor) -> JsonObject:
        """适配工具参数到公共服务命令，不复制唯一性、到期或字段校验。"""
        arguments = call.arguments
        if call.name == ListToolNames.LIST and isinstance(arguments, ListQuery):
            scope = call.config.permissions.list_scope
            return (await service.list(arguments, actor, selected_ids=(
                tuple(scope.list_ids) if scope.mode == "selected" else None
            ))).model_dump(mode="json")
        if isinstance(arguments, GetListInput):
            return (await service.get(arguments.list_id, actor, revision=arguments.revision)).model_dump(mode="json")
        if call.name == ListToolNames.CREATE and isinstance(arguments, CreateListCommand):
            return (await service.create(arguments, actor)).model_dump(mode="json")
        payload = arguments.model_dump(mode="json", exclude_unset=True, exclude={"list_id", "entry_id"})
        if isinstance(arguments, UpdateListInput):
            return (await service.update(arguments.list_id, UpdateListCommand.model_validate(payload), actor)).model_dump(mode="json")
        if isinstance(arguments, DeleteListInput):
            return (await service.delete(arguments.list_id, DeleteListCommand.model_validate(payload), actor)).model_dump(mode="json")
        if isinstance(arguments, ListEntriesInput):
            return (await service.entries(arguments.list_id, ListEntryQuery.model_validate(payload), actor)).model_dump(mode="json")
        if isinstance(arguments, CreateListEntryInput):
            return (await service.create_entry(arguments.list_id, CreateListEntryCommand.model_validate(payload), actor)).model_dump(mode="json")
        if isinstance(arguments, UpdateListEntryInput):
            return (await service.update_entry(arguments.list_id, arguments.entry_id, UpdateListEntryCommand.model_validate(payload), actor)).model_dump(mode="json")
        if isinstance(arguments, DeleteListEntryInput):
            return (await service.delete_entry(arguments.list_id, arguments.entry_id, DeleteListEntryCommand.model_validate(payload), actor)).model_dump(mode="json")
        if isinstance(arguments, ListEntryTargetInput):
            return (await service.entry(arguments.list_id, arguments.entry_id, actor)).model_dump(mode="json")
        if isinstance(arguments, MatchListInput):
            return (await service.match(arguments.list_id, MatchListQuery(values=arguments.values), actor)).model_dump(mode="json")
        raise DomainError("TOOL_NOT_ALLOWED", "名单工具未实现", 403)
