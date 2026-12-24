"""Agent 规则工具：实时权限交集、Profile 范围、运行 fencing 与原子副作用回执。"""

import asyncio
from dataclasses import dataclass

from pydantic import BaseModel, Field, ValidationError, model_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.execution_policy import AgentExecutionPolicy
from agent_platform.modules.agents.models import AgentToolReceipt
from agent_platform.modules.agents.policy_access import AgentPolicyAccess
from agent_platform.modules.agents.schemas import AgentConfig, AgentPolicyContext, ListResourceScope
from agent_platform.modules.agents.tool_contracts import ToolConfiguration
from agent_platform.modules.agents.tool_names import PolicyToolNames
from agent_platform.modules.agents.tools.components import (
    COMPONENT_MUTATIONS,
    COMPONENT_TOOL_PERMISSIONS,
    COMPONENT_TOOL_SCHEMAS,
    CandidateToolAdapter,
    ComponentRevisionInput,
    ComponentTargetInput,
)
from agent_platform.modules.agents.tools.execution_access import (
    AgentToolAccess,
    ToolExecutionAccess,
    tool_configuration,
)
from agent_platform.modules.agents.tools.policy_management import (
    POLICY_MANAGEMENT_PERMISSIONS,
    POLICY_MANAGEMENT_SCHEMAS,
    CreatePolicyInput,
    ListPolicyDraftsInput,
    PolicyManagementAdapter,
    PolicyTargetInput,
)
from agent_platform.modules.agents.tools.revision_errors import CandidateRevisionArgumentMismatch
from agent_platform.modules.agents.tools.simulation_access import (
    AgentSimulationAccess,
    SimulationAccessTarget,
)
from agent_platform.modules.changes.models import (
    Change,
    ChangeOrigin,
    ConfigurationStorage,
    Publication,
)
from agent_platform.modules.changes.schemas import (
    CheckCommand,
    CreateChangeCommand,
    PublishCommand,
    RevisionCommand,
    SaveChangeCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.connections.doris_schemas import DorisToolContext
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.models import Policy, PolicyVersion
from agent_platform.modules.policies.schemas import JsonObject, PolicyBundle, StrictModel
from agent_platform.modules.runs.business_identity import BusinessId, BusinessIdErrorCode
from agent_platform.modules.runs.schemas import GenericRunCommand, RunClaim, RunOrigin
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.runs.simulation import SimulationService
from agent_platform.orchestration.policy_runner import PolicyRunner
from agent_platform.shared.contracts import DomainError, InputRejectedError, ToolFeedbackError
from agent_platform.shared.input_validation import InputValidation
from agent_platform.shared.json import check_size, digest
from agent_platform.shared.observability.contracts import MetricsRecorder
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


class ListRulesInput(StrictModel):
    """仅分页当前 Profile 明确授权的策略。"""

    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=30, ge=1, le=100)


class GetRuleInput(StrictModel):
    """读取指定历史发布包或指定候选；省略目标时使用可信会话绑定。"""

    policy_id: str = Field(default="", description="策略ID，使用候选目录条目的policy_id；仅已绑定策略的会话可以省略")
    change_id: str | None = Field(default=None, description="候选ID，使用候选目录条目的id；不能代替policy_id")
    version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def exclusive_target(self) -> "GetRuleInput":
        """历史版本与候选不能同时选择。"""
        if self.change_id is not None and self.version is not None:
            raise ValueError("version 与 change_id 互斥")
        return self


class CreateDraftInput(StrictModel):
    """新草稿以当前版本为基线；已绑定候选的会话不能创建或切换新候选。"""

    policy_id: str
    bundle: JsonObject
    base_version: int | None = Field(default=None, ge=1)


class ChangeInput(StrictModel):
    """候选标识由服务端解析归属策略，不能绕过 Profile 范围。"""

    change_id: str = ""


class ChangeRevisionInput(ChangeInput):
    """修改或状态流转必须指定所见 revision。"""

    expected_revision: int | None = Field(default=None, ge=1)


class CheckRuleInput(ChangeRevisionInput):
    """校验引用真实模拟与回放证据，不允许模型提交通过标志。"""

    fixed_sample_runs: dict[str, str] = Field(default_factory=dict, max_length=50)
    replay_run_ids: list[str] = Field(default_factory=list, max_length=100)


class SaveDraftInput(ChangeRevisionInput):
    """保存后旧校验与批准失效。"""

    bundle: JsonObject


class _AcceptedSimulationInput(ChangeRevisionInput):
    """仅用于重读新增业务编号前的已持久模拟回执，不能接受新的模拟。"""

    inputs: JsonObject


class SimulateRuleInput(_AcceptedSimulationInput):
    """新模拟显式关联业务编号，产生固定子 run 与证据，不发布规则。"""

    business_id: BusinessId


LEGACY_RULE_TOOL_SCHEMAS: dict[str, type[BaseModel]] = {
    "rules.list": ListRulesInput,
    "rules.get": GetRuleInput,
    "rules.create_draft": CreateDraftInput,
    "rules.save_draft": SaveDraftInput,
    "rules.check": CheckRuleInput,
    "rules.diff": ChangeInput,
    "rules.simulate": SimulateRuleInput,
    "rules.submit_review": ChangeRevisionInput,
    "rules.publish": ChangeInput,
}

RULE_TOOL_SCHEMAS: dict[str, type[BaseModel]] = {
    **LEGACY_RULE_TOOL_SCHEMAS, **POLICY_MANAGEMENT_SCHEMAS, **COMPONENT_TOOL_SCHEMAS,
}

REVISION_TOOL_NAMES = frozenset({
    "rules.save_draft", "rules.check", "rules.simulate", "rules.submit_review",
}) | COMPONENT_MUTATIONS

CHANGE_TOOL_NAMES = frozenset({
    "rules.save_draft", "rules.check", "rules.diff", "rules.simulate", "rules.submit_review", "rules.publish",
}) | frozenset(COMPONENT_TOOL_SCHEMAS)


class RuleToolPermissions:
    """工具能力单点映射，没有任何 approve 分支。"""

    REQUIRED = {
        "rules.list": Permission.READ,
        "rules.get": Permission.READ,
        "rules.create_draft": Permission.EDIT,
        "rules.save_draft": Permission.EDIT,
        "rules.check": Permission.EDIT,
        "rules.diff": Permission.READ,
        "rules.simulate": Permission.EXECUTE,
        "rules.submit_review": Permission.EDIT,
        "rules.publish": Permission.PUBLISH,
        **POLICY_MANAGEMENT_PERMISSIONS,
        **COMPONENT_TOOL_PERMISSIONS,
    }
    READ_ONLY = frozenset(name for name, permission in REQUIRED.items() if permission == Permission.READ)
    FORCED_INTERRUPT = frozenset({"rules.publish", PolicyToolNames.ROLLBACK, PolicyToolNames.DELETE})


@dataclass(frozen=True, kw_only=True)
class RuleToolCall:
    """把工具调用业务信息与可信执行上下文分开传递。"""

    name: str
    arguments: BaseModel
    tool_call_id: str
    input_digest: str
    config: AgentConfig | ToolConfiguration


class RuleToolGateway:
    """数据库行锁序列化同一 Agent 的规则副作用，回执与副作用共同提交。"""

    def __init__(
        self,
        database: Database,
        settings: Settings,
        runner: PolicyRunner,
        *,
        metrics: MetricsRecorder | None = None,
        access: ToolExecutionAccess | None = None,
    ) -> None:
        self.execution_access = access or AgentToolAccess()
        self.metrics = metrics
        self.database = database
        self.settings = settings
        self.runner = runner
        self.runs = RunService(database, settings, metrics=metrics)
        self.simulation_access = AgentSimulationAccess(database, settings)
        self.components = CandidateToolAdapter(settings)
        self.management = PolicyManagementAdapter(settings, metrics=metrics)

    async def run(
        self,
        name: str,
        arguments: JsonObject,
        tool_call_id: str,
        claim: RunClaim,
        config: AgentConfig | ToolConfiguration,
    ) -> JsonObject:
        """工具 schema 不接受身份字段；重放前同样重新核验权限、范围与有效 attempt。"""
        config = tool_configuration(config)
        fixed = self.execution_access.fixed(claim)
        if name not in RULE_TOOL_SCHEMAS or name not in config.tools.builtin or name not in fixed.tools.builtin:
            raise DomainError("TOOL_NOT_ALLOWED", "当前 Profile 未开放此规则工具", 403)
        config = self._restrict_config(fixed, config)
        AgentExecutionPolicy.require(claim, name)
        if not tool_call_id or len(tool_call_id) > 160:
            raise DomainError("INVALID_TOOL_CALL_ID", "工具调用标识缺失或过长")
        InputValidation.check_size(arguments, self.settings.payload_max_bytes)
        original_digest = digest({"name": name, "arguments": arguments})
        if name not in LEGACY_RULE_TOOL_SCHEMAS:
            # 新工具固定有效范围，目录回执不能在调用侧进一步收权后泄露旧宽结果。
            original_digest = digest({"name": name, "arguments": arguments, "scope": {
                "policy_scope": config.permissions.policy_scope,
                "policy_ids": sorted(config.permissions.policy_ids) if config.permissions.policy_scope == "selected" else [],
                "connection_ids": sorted(config.permissions.connection_ids),
                "list_scope": config.permissions.list_scope.model_dump(mode="json"),
            }})
        arguments = await self._context_arguments(name, arguments, tool_call_id, claim)
        parsed: BaseModel
        try:
            if name == "rules.simulate" and "business_id" not in arguments:
                # 旧回执仍以原参数摘要核验；_simulate 只允许它命中已经接受的子运行。
                parsed = _AcceptedSimulationInput.model_validate(arguments)
            else:
                parsed = RULE_TOOL_SCHEMAS[name].model_validate(arguments)
        except ValidationError as error:
            raise InputValidation.rejected(error, message="规则工具参数不符合 schema") from None
        if not (claim.inputs.get("policy_context") if self.execution_access.uses_agent_context else None) and name in LEGACY_RULE_TOOL_SCHEMAS:
            legacy_arguments = parsed.model_dump(mode="json")
            if isinstance(parsed, GetRuleInput) and parsed.version is None:
                legacy_arguments.pop("version")
            original_digest = digest({"name": name, "arguments": legacy_arguments})
        if name == "rules.list" and self._maintenance_scope(config) != self._maintenance_scope(fixed):
            # 正常固定配置仍逐字使用旧摘要；调用侧额外收权属于新的目录请求，
            # 连同total也不能复用旧宽范围事实，窄范围的相同调用则可稳定重放。
            original_digest = digest({
                "original_input_digest": original_digest,
                "maintenance_scope": self._maintenance_scope(config),
            })
        call = RuleToolCall(
            name=name,
            arguments=parsed,
            tool_call_id=tool_call_id,
            input_digest=original_digest,
            config=config,
        )
        if isinstance(parsed, _AcceptedSimulationInput):
            return await self._simulate(call, claim)
        async with self.database.sessions.begin() as session:
            from agent_platform.modules.bots.repository import lock_claim

            await lock_claim(session, claim)
            await RunService.fenced(session, claim)
            actor = await self._authorize(session, call, claim)
            receipt = await self._receipt(session, call, claim)
            if receipt:
                return receipt.result
            result = await self._execute(session, call, actor, claim)
            check_size(result, self.settings.payload_max_bytes)
            session.add(
                AgentToolReceipt(
                    run_id=claim.internal_id,
                    tool_call_id=call.tool_call_id,
                    input_digest=call.input_digest,
                    result=result,
                )
            )
            await session.flush()
            return result

    @staticmethod
    def _maintenance_scope(config: AgentConfig | ToolConfiguration) -> JsonObject:
        """只表达目录维护范围；tenant下的history ID不影响策略目录。"""
        return JSON_OBJECT_ADAPTER.validate_python({
            "mode": config.permissions.policy_scope,
            "policy_ids": sorted(config.permissions.policy_ids)
            if config.permissions.policy_scope == "selected" else [],
        })

    @staticmethod
    def _restrict_config(fixed: AgentConfig | ToolConfiguration, requested: AgentConfig | ToolConfiguration) -> ToolConfiguration:
        """调用者可进一步收权，不能用传入配置扩大父运行固定资源快照。"""
        result = tool_configuration(fixed)
        fixed_permissions, requested_permissions = fixed.permissions, requested.permissions
        if fixed_permissions.policy_scope == "tenant":
            result.permissions.policy_scope = requested_permissions.policy_scope
            result.permissions.policy_ids = list(requested_permissions.policy_ids)
        elif requested_permissions.policy_scope != "tenant":
            result.permissions.policy_ids = [value for value in fixed_permissions.policy_ids if value in requested_permissions.policy_ids]
        result.permissions.connection_ids = [value for value in fixed_permissions.connection_ids if value in requested_permissions.connection_ids]
        fixed_lists, requested_lists = fixed_permissions.list_scope, requested_permissions.list_scope
        if fixed_lists.mode == "tenant":
            result.permissions.list_scope = requested_lists.model_copy(deep=True)
        elif requested_lists.mode != "tenant":
            result.permissions.list_scope = ListResourceScope(list_ids=[value for value in fixed_lists.list_ids if value in requested_lists.list_ids])
        return result

    async def _context_arguments(
        self, name: str, arguments: JsonObject, tool_call_id: str, claim: RunClaim
    ) -> JsonObject:
        """仅以接受时上下文及本 run 已提交回执补全参数；绝不查询最新候选替代选择。

        回执摘要使用原参数，重试同一调用时不会因本工具推进修订而产生伪冲突。
        """
        context_data = (claim.inputs.get("policy_context") if self.execution_access.uses_agent_context else None)
        result = dict(arguments)
        if context_data:
            context = AgentPolicyContext.model_validate(context_data)
            if name == "rules.get":
                result.setdefault("policy_id", context.policy_id)
                if not result.get("version") and context.change_id:
                    result.setdefault("change_id", context.change_id)
            if name in POLICY_MANAGEMENT_SCHEMAS and name != PolicyToolNames.CREATE:
                result.setdefault("policy_id", context.policy_id)
                if name == PolicyToolNames.DRAFTS and context.change_id:
                    result.setdefault("change_id", context.change_id)
            if context.change_id and name in CHANGE_TOOL_NAMES:
                result.setdefault("change_id", context.change_id)
                if name in REVISION_TOOL_NAMES:
                    async with self.database.sessions() as session:
                        revision = await self._context_revision(
                            session, context, claim, exclude_call=tool_call_id
                        )
                    result.setdefault("expected_revision", revision)
        if name in REVISION_TOOL_NAMES and not result.get("expected_revision"):
            raise InputRejectedError("INVALID_TOOL_ARGUMENTS", "未绑定候选的工具调用必须显式提供修订")
        if name == "rules.get" and not result.get("policy_id"):
            # 省略只允许可信会话补全；不能把空策略ID查询成资源不存在，也不猜最新候选。
            raise InputRejectedError("INVALID_TOOL_ARGUMENTS", "读取规则需要policy_id；请使用候选目录条目的policy_id，change_id不能代替策略ID")
        return result

    @staticmethod
    async def _context_revision(
        session: AsyncSession,
        context: AgentPolicyContext,
        claim: RunClaim,
        exclude_call: str | None = None,
    ) -> int:
        """工具预算限制回执数量；只接受此 run 对同一候选已提交的修订推进。"""
        query = select(AgentToolReceipt.result).where(AgentToolReceipt.run_id == claim.internal_id)
        if exclude_call:
            query = query.where(AgentToolReceipt.tool_call_id != exclude_call)
        results = (await session.scalars(query)).all()
        revisions = [context.expected_revision or 1]
        for item in results:
            revision = item.get("revision")
            if item.get("id") == context.change_id and isinstance(revision, int):
                revisions.append(revision)
        return max(revisions)

    async def _authorize_context(
        self, session: AsyncSession, call: RuleToolCall, claim: RunClaim, actor: Actor
    ) -> None:
        """同策略并存草稿也不可漂移；等待人工后重新验证内容修订。"""
        raw = (claim.inputs.get("policy_context") if self.execution_access.uses_agent_context else None)
        if not raw:
            return
        context = AgentPolicyContext.model_validate(raw)
        arguments = call.arguments
        if isinstance(arguments, CreatePolicyInput):
            raise InputRejectedError("POLICY_CONTEXT_MISMATCH", "当前会话已绑定策略，不能新建其他策略", 409,
                                     correction="本次未创建策略。继续处理本会话绑定的策略；需要其他策略时请用户进入对应会话。")
        if (
            isinstance(arguments, (GetRuleInput, CreateDraftInput, PolicyTargetInput, ListPolicyDraftsInput))
            and arguments.policy_id != context.policy_id
        ):
            raise InputRejectedError("POLICY_CONTEXT_MISMATCH", "工具目标不是会话绑定的策略", 409,
                                     correction="本次目标调用未执行。使用本会话固定策略；不能通过工具切换会话目标。")
        if not context.change_id or call.name in {"rules.list", PolicyToolNames.VERSIONS}:
            return
        if isinstance(arguments, ListPolicyDraftsInput):
            if arguments.change_id != context.change_id:
                raise InputRejectedError("POLICY_CONTEXT_MISMATCH", "目录目标不是会话绑定的候选", 409,
                                         correction="本次目录查询未执行。省略候选参数以使用本会话绑定，或显式使用同一候选。")
            return
        if isinstance(arguments, CreateDraftInput):
            raise InputRejectedError(
                "POLICY_CONTEXT_MISMATCH", "当前会话已绑定候选，不能创建新草稿或切换候选", 409,
                correction="本次未创建草稿。可读取当前绑定候选并说明限制；如需新草稿，请用户在页面创建或选择可编辑草稿并进入对应会话。已发布或归档候选不可直接编辑。",
            )
        target = arguments.change_id if isinstance(arguments, (GetRuleInput, ChangeInput, ComponentTargetInput)) else None
        if isinstance(arguments, GetRuleInput) and arguments.version is not None:
            return
        if target != context.change_id:
            raise InputRejectedError("POLICY_CONTEXT_MISMATCH", "工具目标不是会话绑定的候选", 409,
                                     correction="本次目标调用未执行。读取并使用本会话绑定候选；不要更换目标或重做已成功操作。")
        # 先允许已提交回执重放；不会重做副作用，也不据新内容生成旧成功结果。
        if await self._receipt(session, call, claim):
            return
        change = await RuleService(
            session, self.settings, autocommit=False, metrics=self.metrics
        ).get(target, actor, lock=True)
        expected = await self._context_revision(session, context, claim)
        if change.revision != expected:
            raise DomainError("REVISION_CONFLICT", "候选已被其他编辑修改，请刷新后开始新一轮", 409)
        if isinstance(arguments, (ChangeRevisionInput, ComponentRevisionInput)) and arguments.expected_revision != expected:
            # 同批模型调用可能都带推进前的修订；只反馈确有本轮提交证据的旧参数，
            # 不替换显式CAS、不追随其他编辑，也不把未来修订当作可修正的旧调用。
            if (
                arguments.expected_revision is not None
                and arguments.expected_revision < expected
                and expected > (context.expected_revision or 1)
            ):
                raise CandidateRevisionArgumentMismatch(expected)
            raise DomainError("REVISION_CONFLICT", "调用修订与本轮已确认的候选修订不一致，请核对修订后开始新一轮", 409)

    async def _authorize(self, session: AsyncSession, call: RuleToolCall, claim: RunClaim) -> Actor:
        actor = await self.execution_access.authorize(session, claim)
        actor.require(RuleToolPermissions.REQUIRED[call.name])
        if isinstance(call.arguments, _AcceptedSimulationInput):
            actor.require(Permission.DATA_READ)
        try:
            await self._authorize_target(session, call, claim, actor)
        except ToolFeedbackError as error:
            # 相同调用已有回执时只能复验旧事实，不能宣称原操作尚未执行。
            # 身份与权限已先检查；只在拒绝路径额外读取回执，不增加正常查询。
            if await self._receipt(session, call, claim):
                raise DomainError(error.code, error.message, error.status_code) from error
            raise
        return actor

    async def _revalidate(self, session: AsyncSession, call: RuleToolCall, claim: RunClaim) -> Actor:
        """执行后复核即使回执丢失也不得反馈为新的输入拒绝。"""
        try:
            return await self._authorize(session, call, claim)
        except (ToolFeedbackError, CandidateRevisionArgumentMismatch) as error:
            raise DomainError(error.code, error.message, error.status_code) from error

    async def _authorize_target(
        self, session: AsyncSession, call: RuleToolCall, claim: RunClaim, actor: Actor
    ) -> None:
        """在可信身份后检查目标；call封装输入/config，claim封装固定运行事实。"""
        arguments = call.arguments
        raw_context = (claim.inputs.get("policy_context") if self.execution_access.uses_agent_context else None)
        context = AgentPolicyContext.model_validate(raw_context) if raw_context else None
        policy_id: str | None = None
        if isinstance(arguments, CreatePolicyInput) and call.config.permissions.policy_scope != "tenant":
            raise DomainError("POLICY_SCOPE_FORBIDDEN", "新建策略需要明确租户维护范围", 403)
        if isinstance(arguments, (GetRuleInput, CreateDraftInput, PolicyTargetInput, ListPolicyDraftsInput)):
            policy_id = arguments.policy_id
        elif isinstance(arguments, (ChangeInput, ComponentTargetInput)):
            try:
                change = await RuleService(
                    session, self.settings, autocommit=False, metrics=self.metrics
                ).get(arguments.change_id, actor)
            except DomainError as error:
                if error.code != "NOT_FOUND" or (context and context.change_id == arguments.change_id):
                    # 固定候选消失是运行依赖完整性问题，不能要求模型选一个替代目标。
                    raise
                raise InputRejectedError(error.code, error.message, error.status_code,
                                         correction="候选不存在或不可见；从授权候选目录核对目标，不要自动选择最新候选。") from error
            policy_id = (await RuleService(session, self.settings, autocommit=False).get_policy_by_id(change.policy_id, actor)).uid
        if policy_id is not None:
            AgentPolicyAccess.require(call.config, policy_id)
            if call.name in POLICY_MANAGEMENT_SCHEMAS or isinstance(arguments, CreateDraftInput):
                try:
                    await RuleService(session, self.settings, autocommit=False).get_policy(policy_id, actor)
                except DomainError as error:
                    if error.code != "NOT_FOUND" or (context and context.policy_id == policy_id):
                        raise
                    raise InputRejectedError(error.code, error.message, error.status_code,
                                             correction="策略不存在或不可见；请从授权策略目录核对 policy_id。") from error
        await self._authorize_context(session, call, claim, actor)
        if call.name in COMPONENT_TOOL_SCHEMAS:
            await self.components.require_resources(session, arguments, actor, config=call.config)

    async def _receipt(
        self, session: AsyncSession, call: RuleToolCall, claim: RunClaim
    ) -> AgentToolReceipt | None:
        receipt = await session.scalar(
            select(AgentToolReceipt).where(
                AgentToolReceipt.run_id == claim.internal_id,
                AgentToolReceipt.tool_call_id == call.tool_call_id,
            )
        )
        if receipt and receipt.input_digest != call.input_digest:
            raise DomainError("TOOL_IDEMPOTENCY_CONFLICT", "同一工具调用标识已绑定不同输入", 409)
        return receipt

    @staticmethod
    async def _change(session: AsyncSession, row: Change) -> JsonObject:
        return JSON_OBJECT_ADAPTER.validate_python(
            {
                "id": row.uid,
                "policy_id": await session.scalar(select(Policy.uid).where(Policy.id == row.policy_id)),
                "revision": row.revision,
                "status": row.status,
                "origin": row.origin,
                "bundle": row.bundle,
                "base_version": row.base_version,
                "check_report": row.check_report,
                "content_digest": row.content_digest,
            }
        )

    @staticmethod
    def _policy(row: Policy) -> JsonObject:
        return {
            "id": row.uid,
            "name": row.name,
            "scenario": row.scenario,
            "description": row.description,
            "active_version": row.active_version,
            "check_requirements": row.check_requirements,
        }

    @staticmethod
    async def _publication(session: AsyncSession, row: Publication) -> JsonObject:
        return {
            "id": row.uid,
            "policy_id": await session.scalar(select(Policy.uid).where(Policy.id == row.policy_id)),
            "version": row.version,
            "content_digest": row.content_digest,
            "storage": ConfigurationStorage.MYSQL,
        }

    async def _execute(
        self, session: AsyncSession, call: RuleToolCall, actor: Actor, claim: RunClaim
    ) -> JsonObject:
        rules = RuleService(session, self.settings, autocommit=False, metrics=self.metrics)
        arguments = call.arguments
        if call.name in POLICY_MANAGEMENT_SCHEMAS:
            return await self.management.execute(
                session, arguments, actor, config=call.config,
                idempotency_key=digest({"run_id": claim.run_id, "tool_call_id": call.tool_call_id}),
            )
        if call.name in COMPONENT_TOOL_SCHEMAS:
            return await self.components.execute(session, call.name, arguments, actor)
        if call.name == "rules.list" and isinstance(arguments, ListRulesInput):
            conditions = [
                Policy.tenant_id == actor.tenant_id,
                Policy.deleted_at.is_(None),
                AgentPolicyAccess.condition(call.config),
            ]
            if (claim.inputs.get("policy_context") if self.execution_access.uses_agent_context else None):
                context = AgentPolicyContext.model_validate(claim.inputs["policy_context"])
                conditions.append(Policy.uid == parse_public_uid(context.policy_id))
            rows = (
                await session.scalars(
                    select(Policy)
                    .where(*conditions)
                    .order_by(Policy.created_at.desc(), Policy.id.desc())
                    .offset(arguments.offset)
                    .limit(arguments.limit)
                )
            ).all()
            total = await session.scalar(
                select(func.count()).select_from(Policy).where(*conditions)
            )
            return {"items": [self._policy(row) for row in rows], "total": total or 0}
        if call.name == "rules.get" and isinstance(arguments, GetRuleInput):
            try:
                policy = await rules.get_policy(arguments.policy_id, actor)
            except DomainError as error:
                # 只读目标不存在可由模型重新选择；共享服务及其他路径的NOT_FOUND不放行。
                if error.code != "NOT_FOUND":
                    raise
                raw_context = (claim.inputs.get("policy_context") if self.execution_access.uses_agent_context else None)
                if raw_context and AgentPolicyContext.model_validate(raw_context).policy_id == arguments.policy_id:
                    raise DomainError("POLICY_NOT_FOUND", "会话固定策略不存在或不可见", 404) from error
                raise InputRejectedError(
                    "POLICY_NOT_FOUND", "策略不存在或不可见，请从授权策略或候选目录核对policy_id", 404,
                    correction="从授权策略目录核对 policy_id；本次没有修改策略，不自动选择其他会话目标。",
                ) from error
            result = self._policy(policy)
            if arguments.change_id:
                try:
                    change = await rules.get(arguments.change_id, actor)
                except DomainError as error:
                    if error.code != "NOT_FOUND":
                        raise
                    raise InputRejectedError(error.code, error.message, error.status_code,
                                             correction="候选不存在或不可见；从授权候选目录核对 change_id 与 policy_id。") from error
                if change.policy_id != policy.id:
                    raise DomainError("POLICY_SCOPE_FORBIDDEN", "候选不属于指定策略", 403)
                result["change"] = await self._change(session, change)
            elif arguments.version is not None or policy.active_version is not None:
                version = await session.scalar(
                    select(PolicyVersion).where(
                        PolicyVersion.policy_id == policy.id,
                        PolicyVersion.version == (arguments.version or policy.active_version),
                    )
                )
                if version is None:
                    if arguments.version is None:
                        # 生效指针指向的版本缺失属于持久事实损坏，不能提示换一个版本继续。
                        raise DomainError("VERSION_NOT_FOUND", "当前生效指针对应的发布版本不存在", 404)
                    raise InputRejectedError(
                        "VERSION_NOT_FOUND", "指定发布版本不存在", 404,
                        correction="从授权策略的版本目录核对显式 version；不改变当前生效指针或重发业务执行。",
                    )
                result["bundle"] = version.bundle
                result["version"] = version.version
            return result
        if call.name == "rules.create_draft" and isinstance(arguments, CreateDraftInput):
            return await self._change(session,
                await rules.create(
                    arguments.policy_id,
                    CreateChangeCommand(
                        bundle=arguments.bundle, base_version=arguments.base_version
                    ),
                    actor,
                    origin=ChangeOrigin.AGENT_SCHEDULE
                    if claim.mode == "ANALYSIS"
                    else ChangeOrigin.AGENT_CHAT,
                )
            )
        if call.name == "rules.save_draft" and isinstance(arguments, SaveDraftInput):
            return await self._change(session,
                await rules.save(
                    arguments.change_id,
                    SaveChangeCommand(
                        expected_revision=arguments.expected_revision or 1, bundle=arguments.bundle
                    ),
                    actor,
                )
            )
        if isinstance(arguments, ChangeRevisionInput):
            revision = RevisionCommand(expected_revision=arguments.expected_revision or 1)
            if call.name == "rules.check" and isinstance(arguments, CheckRuleInput):
                command = CheckCommand(
                    expected_revision=arguments.expected_revision or 1,
                    fixed_sample_runs=arguments.fixed_sample_runs,
                    replay_run_ids=arguments.replay_run_ids,
                )
                return await self._change(session, await rules.check(arguments.change_id, command, actor))
            if call.name == "rules.submit_review":
                return await self._change(session, await rules.submit_review(arguments.change_id, revision, actor))
        if isinstance(arguments, ChangeInput):
            if call.name == "rules.diff":
                return JSON_OBJECT_ADAPTER.validate_python(
                    await rules.diff(arguments.change_id, actor)
                )
            if call.name == "rules.publish":
                return await self._publication(session,
                    await rules.publish(
                        arguments.change_id,
                        PublishCommand(
                            idempotency_key=digest(
                                {"run_id": claim.run_id, "tool_call_id": call.tool_call_id}
                            )
                        ),
                        actor,
                    )
                )
        raise DomainError("TOOL_NOT_ALLOWED", "规则工具未实现", 403)

    @staticmethod
    def _require_connection_scope(bundle: PolicyBundle, config: AgentConfig | ToolConfiguration) -> None:
        """连接引用别名不是授权 ID；候选与已缓存子运行都核验实际 snapshot.id。"""
        required = {snapshot.id for snapshot in bundle.connections.values()}
        if not required.issubset(config.permissions.connection_ids):
            raise DomainError(
                "CONNECTION_SCOPE_FORBIDDEN", "模拟连接超出当前 Agent Profile 授权范围", 403
            )

    async def _simulate(self, call: RuleToolCall, claim: RunClaim) -> JsonObject:
        arguments = call.arguments
        if not isinstance(arguments, _AcceptedSimulationInput):
            raise InputRejectedError("INVALID_TOOL_ARGUMENTS", "模拟参数类型错误")
        list_scope = call.config.permissions.list_scope
        async with self.database.sessions.begin() as session:
            from agent_platform.modules.bots.repository import lock_claim

            await lock_claim(session, claim)
            await RunService.fenced(session, claim)
            actor = await self._authorize(session, call, claim)
            rules = RuleService(session, self.settings, autocommit=False, metrics=self.metrics)
            candidate = await rules.get(arguments.change_id, actor)
            candidate_policy_uid = (await rules.get_policy_by_id(candidate.policy_id, actor)).uid
            access_context = DorisToolContext(
                execution=claim.context,
                tool_call_id=call.tool_call_id,
                bindings=tuple(call.config.tools.doris_connections),
            )
            receipt = await self._receipt(session, call, claim)
            if receipt:
                simulation_id = str(receipt.result["run_id"])
                fixed = await self.runs.get(simulation_id, actor)
                self._require_connection_scope(
                    PolicyBundle.model_validate(fixed.bundle), call.config
                )
                access_target = SimulationAccessTarget(
                    policy_id=candidate_policy_uid,
                    base_version=candidate.base_version,
                    bundle=PolicyBundle.model_validate(fixed.bundle),
                )
                await self.simulation_access.revalidate(
                    session, access_target, access_context,
                    list_scope=list_scope,
                )
                if receipt.result.get("receipt_status") == "COMPLETED":
                    return receipt.result
            else:
                if not isinstance(arguments, SimulateRuleInput):
                    raise InputRejectedError(BusinessIdErrorCode.REQUIRED, "新模拟必须提供 business_id", 422)
                rules.assert_revision(candidate, arguments.expected_revision or 1)
                plan = await asyncio.to_thread(
                    PolicyCompiler().compile_snapshot, candidate.bundle, candidate.content_digest
                )
                self._require_connection_scope(plan.bundle, call.config)
                access_target = SimulationAccessTarget(
                    policy_id=candidate_policy_uid,
                    base_version=candidate.base_version,
                    bundle=plan.bundle,
                )
                await self.simulation_access.validate(
                    session, access_target, access_context,
                    list_scope=list_scope,
                )
                child = await self.runs.accept_generic(
                    session,
                    GenericRunCommand(
                        kind="SIMULATION",
                        business_id=arguments.business_id,
                        mode="AGENT_SIMULATION",
                        request_id=digest(
                            {"run_id": claim.run_id, "tool_call_id": call.tool_call_id}
                        ),
                        scenario="agent-simulation",
                        policy_id=candidate_policy_uid,
                        candidate_change_id=candidate.uid,
                        candidate_revision=candidate.revision,
                        payload=arguments.inputs,
                        snapshot=plan.snapshot,
                        deadline_seconds=self.settings.run_lease_seconds,
                    ),
                    actor,
                    origin=RunOrigin(run_id=claim.run_id),
                )
                await self.execution_access.child_accepted(session, claim, child)
                simulation_id = child.uid
                session.add(
                    AgentToolReceipt(
                        run_id=claim.internal_id,
                        tool_call_id=call.tool_call_id,
                        input_digest=call.input_digest,
                        result={"receipt_status": "PENDING", "run_id": simulation_id},
                    )
                )
        # 外部取数发生在父 run 锁释放后；子 run 自己使用 token/快照防重复。
        output = await SimulationService(
            self.database, self.settings, self.runner, metrics=self.metrics
        ).execute(simulation_id, actor)
        result = JSON_OBJECT_ADAPTER.validate_python({**output, "receipt_status": "COMPLETED"})
        async with self.database.sessions.begin() as session:
            from agent_platform.modules.bots.repository import lock_claim

            await lock_claim(session, claim)
            await RunService.fenced(session, claim)
            await self._revalidate(session, call, claim)
            await self.simulation_access.revalidate(
                session, access_target, access_context,
                list_scope=list_scope,
            )
            receipt = await self._receipt(session, call, claim)
            if receipt is None:
                raise DomainError("TOOL_RECEIPT_MISSING", "模拟回执缺失", 409)
            receipt.result = result
        return result
