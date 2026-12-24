"""Skill 管理网关：固定范围、实时权限和原子资产/审计/调用回执。

运行使用的 Skill 绑定与管理授权互相独立；修改不替换当前运行快照。
所有业务规则复用 AgentAssetService，网关只适配参数与可信执行上下文。
"""

from dataclasses import dataclass
from typing import Final

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.modules.agents.assets import AgentAssetService, AssetKinds
from agent_platform.modules.agents.execution_policy import AgentExecutionPolicy
from agent_platform.modules.agents.management_schemas import DeleteAssetCommand
from agent_platform.modules.agents.models import AgentToolReceipt
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    AssetVersionQuery,
    CreateSkillCommand,
    SkillManagementLimits,
    SkillResourceScope,
    UpdateSkillAssetCommand,
)
from agent_platform.modules.agents.tool_contracts import ToolConfiguration
from agent_platform.modules.agents.tools.execution_access import (
    AgentToolAccess,
    ToolExecutionAccess,
    tool_configuration,
)
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.schemas import JsonObject, StrictModel
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError, InputRejectedError
from agent_platform.shared.input_validation import InputValidation
from agent_platform.shared.json import check_size, digest


class SkillToolNames:
    """目录、发布校验和实际执行共享稳定协议名称。"""

    LIST: Final = "skills.list"
    GET: Final = "skills.get"
    CREATE: Final = "skills.create"
    UPDATE: Final = "skills.update"
    DELETE: Final = "skills.delete"
    VERSIONS: Final = "skills.list_versions"


class ListSkillsInput(StrictModel):
    """仅分页返回授权资产元数据，正文通过 get 按需读取。"""

    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=SkillManagementLimits.PAGE_DEFAULT, ge=1, le=SkillManagementLimits.PAGE_MAX)
    include_deleted: bool = False


class SkillTargetInput(StrictModel):
    """资产公开标识不携带租户或可信身份。"""

    skill_id: str = Field(min_length=1, max_length=36)


class GetSkillInput(SkillTargetInput):
    """省略 revision 读当前内容；指定时只读该不可变修订，绝不回退 latest。"""

    revision: int | None = Field(default=None, ge=1)


class UpdateSkillInput(UpdateSkillAssetCommand, SkillTargetInput):
    """CAS 更新整包或元数据；省略 files 保留已有附属文件。"""


class DeleteSkillInput(DeleteAssetCommand, SkillTargetInput):
    """按所见修订软删，保留正文历史并记录原因。"""


class SkillVersionsInput(AssetVersionQuery, SkillTargetInput):
    """分页版本摘要，不一次加载所有历史正文。"""


SKILL_TOOL_SCHEMAS: dict[str, type[BaseModel]] = {
    SkillToolNames.LIST: ListSkillsInput,
    SkillToolNames.GET: GetSkillInput,
    SkillToolNames.CREATE: CreateSkillCommand,
    SkillToolNames.UPDATE: UpdateSkillInput,
    SkillToolNames.DELETE: DeleteSkillInput,
    SkillToolNames.VERSIONS: SkillVersionsInput,
}
SKILL_TOOL_DESCRIPTIONS: dict[str, str] = {
    SkillToolNames.LIST: "分页发现授权范围内 Skill 元数据，不加载正文",
    SkillToolNames.GET: "读取 Skill 当前内容或明确 revision 的完整技能包；不会回退到最新版本",
    SkillToolNames.CREATE: "创建 Skill 与首个修订；需要明确授予当前租户管理范围，不自动绑定 Agent",
    SkillToolNames.UPDATE: "按 expected_revision 修改 Skill 内容、附属文件、名称、说明或启停；产生新修订但不替换运行快照",
    SkillToolNames.DELETE: "按 expected_revision 和原因软删除 Skill，禁止新使用并保留历史；删除不会取消已经发送的调用",
    SkillToolNames.VERSIONS: "分页读取 Skill 修订号、摘要与时间；正文通过 skills.get 指定 revision 读取",
}


class SkillToolPermissions:
    """Skill 正文是配置，读取需要 read，修改另外需要 edit。"""

    MUTATING: Final = frozenset({SkillToolNames.CREATE, SkillToolNames.UPDATE, SkillToolNames.DELETE})

    @classmethod
    def required(cls, name: str) -> tuple[Permission, ...]:
        """目录提示与实际工具执行使用同一权限集合。"""
        return (Permission.READ, *((Permission.EDIT,) if name in cls.MUTATING else ()))


@dataclass(frozen=True, kw_only=True)
class SkillToolCall:
    """原始输入摘要绑定有效管理范围，不能复用另一范围的成功回执。"""

    name: str
    arguments: BaseModel
    tool_call_id: str
    input_digest: str
    scope: SkillResourceScope


class AgentSkillGateway:
    """父运行锁串行化同一调用；资产与回执失败时共同回滚。"""

    MAX_CALL_ID_CHARS: Final = 160

    def __init__(self, database: Database, settings: Settings, *, access: ToolExecutionAccess | None = None) -> None:
        self.execution_access = access or AgentToolAccess()
        self.database, self.settings = database, settings

    async def run(self, name: str, arguments: JsonObject, tool_call_id: str,
                  claim: RunClaim, config: AgentConfig | ToolConfiguration) -> JsonObject:
        """执行有界管理用例；任何成功回执返回前仍复验身份、Profile 与 fence。"""
        config = tool_configuration(config)
        fixed = self.execution_access.fixed(claim)
        if name not in SKILL_TOOL_SCHEMAS or name not in fixed.tools.builtin or name not in config.tools.builtin:
            raise DomainError("TOOL_NOT_ALLOWED", "当前 Profile 未开放此 Skill 工具", 403)
        AgentExecutionPolicy.require(claim, name)
        if not tool_call_id or len(tool_call_id) > self.MAX_CALL_ID_CHARS:
            raise DomainError("INVALID_TOOL_CALL_ID", "工具调用标识缺失或过长")
        InputValidation.check_size(arguments, self.settings.payload_max_bytes)
        try:
            parsed = SKILL_TOOL_SCHEMAS[name].model_validate(arguments)
        except ValidationError as error:
            raise InputValidation.rejected(error, message="Skill 工具参数不符合 schema") from None
        scope = fixed.permissions.skill_scope.intersect(config.permissions.skill_scope)
        call = SkillToolCall(name=name, arguments=parsed, tool_call_id=tool_call_id, scope=scope,
            input_digest=digest({"name": name, "arguments": arguments,
                                 "scope": {"mode": scope.mode, "skill_ids": sorted(scope.skill_ids)}}))
        async with self.database.sessions.begin() as session:
            actor = await self._authorize(session, call, claim)
            receipt = await session.scalar(select(AgentToolReceipt).where(
                AgentToolReceipt.run_id == claim.internal_id, AgentToolReceipt.tool_call_id == tool_call_id))
            if receipt is not None:
                if receipt.input_digest != call.input_digest:
                    raise DomainError("TOOL_IDEMPOTENCY_CONFLICT", "同一工具调用标识已绑定不同输入或范围", 409)
                return receipt.result
            service = AgentAssetService(session, self.settings, autocommit=False)
            try:
                result = await self._execute(service, call, actor)
            except DomainError as error:
                # 只转换新管理调用；运行固定依赖、已有回执及后置撤权不经此处。
                if not self._is_management_rejection(error, call.arguments):
                    raise
                raise InputRejectedError(error.code, error.message, error.status_code, correction=(
                    "本次 Skill 管理操作未提交。读取授权 Skill 目录和版本列表，核对目标与修订；"
                    "已删除的 Skill 只能读取历史，不可继续编辑。不要修改本轮固定绑定或重做已成功操作。"
                )) from error
            check_size(result, self.settings.payload_max_bytes)
            await self._authorize(session, call, claim)
            session.add(AgentToolReceipt(run_id=claim.internal_id, tool_call_id=tool_call_id,
                                        input_digest=call.input_digest, result=result))
            await session.flush()
            return result

    @staticmethod
    def _is_management_rejection(error: DomainError, arguments: BaseModel) -> bool:
        """显式目标/历史修订可纠正；当前版本或新写入资产的缺失仍是完整性故障。"""
        if error.code == "ASSET_NOT_FOUND":
            return isinstance(arguments, SkillTargetInput)
        if error.code == "ASSET_REVISION_NOT_FOUND":
            return isinstance(arguments, GetSkillInput) and arguments.revision is not None
        if error.code == "ASSET_DELETED":
            return isinstance(arguments, UpdateSkillInput)
        return False

    async def _authorize(self, session: AsyncSession, call: SkillToolCall, claim: RunClaim) -> Actor:
        """固定范围不能扩大实时身份权限，使用技能不隐含管理能力。"""
        from agent_platform.modules.bots.repository import lock_claim

        await lock_claim(session, claim)
        await RunService.fenced(session, claim)
        actor = await self.execution_access.authorize(session, claim)
        for permission in SkillToolPermissions.required(call.name):
            actor.require(permission)
        if call.name == SkillToolNames.CREATE and call.scope.mode != "tenant":
            raise DomainError("SKILL_SCOPE_FORBIDDEN", "新建 Skill 需要当前租户管理范围", 403)
        if isinstance(call.arguments, SkillTargetInput) and not call.scope.permits(call.arguments.skill_id):
            raise DomainError("SKILL_SCOPE_FORBIDDEN", "Skill 不在当前 Profile 的管理范围", 403)
        return actor

    @staticmethod
    async def _execute(service: AgentAssetService, call: SkillToolCall, actor: Actor) -> JsonObject:
        """只做工具 DTO 到现有资产用例的适配，保持统一业务校验与审计。"""
        arguments = call.arguments
        if isinstance(arguments, ListSkillsInput):
            return await service.list(AssetKinds.SKILL, actor, arguments.offset, arguments.limit,
                include_deleted=arguments.include_deleted,
                selected_ids=tuple(call.scope.skill_ids) if call.scope.mode == "selected" else None)
        if isinstance(arguments, GetSkillInput):
            if arguments.revision is not None:
                return await service.version_detail(arguments.skill_id, AssetKinds.SKILL, arguments.revision, actor)
            return await service.describe(await service.get(arguments.skill_id, AssetKinds.SKILL, actor))
        if isinstance(arguments, CreateSkillCommand):
            return await service.create_skill(arguments, actor)
        payload = arguments.model_dump(mode="json", exclude_unset=True, exclude={"skill_id"})
        if isinstance(arguments, UpdateSkillInput):
            return await service.update_skill_asset(arguments.skill_id, UpdateSkillAssetCommand.model_validate(payload), actor)
        if isinstance(arguments, DeleteSkillInput):
            return await service.delete(arguments.skill_id, AssetKinds.SKILL, DeleteAssetCommand.model_validate(payload), actor)
        if isinstance(arguments, SkillVersionsInput):
            return await service.version_options(arguments.skill_id, AssetKinds.SKILL, AssetVersionQuery.model_validate(payload), actor)
        raise DomainError("TOOL_NOT_ALLOWED", "Skill 工具未实现", 403)
