"""MCP 规则薄适配：与 HTTP/Agent 共用 RuleService、SimulationService，不提供审核批准。"""

from typing import Annotated

from mcp.server.fastmcp import FastMCP
from pydantic import Field
from sqlalchemy import func, select

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.entrypoints.mcp.auth import PlatformTokenVerifier
from agent_platform.entrypoints.mcp.config import MCPSettings
from agent_platform.modules.changes.models import ChangeOrigin
from agent_platform.modules.changes.schemas import (
    CheckCommand,
    CreateChangeCommand,
    PublishCommand,
    RevisionCommand,
    SaveChangeCommand,
    SimulationCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.policies.models import Policy, PolicyVersion
from agent_platform.modules.policies.read_models import PolicyResponse
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.modules.runs.simulation import SimulationService, SimulationTarget
from agent_platform.orchestration.policy_runner import PolicyRunner
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import check_size
from agent_platform.shared.observability.contracts import MetricsRecorder
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


class MCPRuleTools:
    """只负责身份、协议和范围处理；事务、校验、审核与发布仍归现有应用服务。"""

    def __init__(
        self,
        database: Database,
        settings: Settings,
        config: MCPSettings,
        runner: PolicyRunner,
        *,
        metrics: MetricsRecorder | None = None,
    ) -> None:
        self.metrics = metrics
        self.database, self.settings, self.config = database, settings, config
        self.identity = PlatformTokenVerifier(database, settings)
        self.simulations = SimulationService(database, settings, runner, metrics=metrics)

    def register(self, server: FastMCP) -> None:
        """工具采用固定注册表，既不导出 approve，也不允许客户端指定服务方法。"""
        server.add_tool(self.list_rules, name="rules.list")
        server.add_tool(self.get_rule, name="rules.get")
        server.add_tool(self.create_draft, name="rules.create_draft")
        server.add_tool(self.save_draft, name="rules.save_draft")
        server.add_tool(self.check, name="rules.check")
        server.add_tool(self.diff, name="rules.diff")
        server.add_tool(self.simulate, name="rules.simulate")
        server.add_tool(self.submit_review, name="rules.submit_review")
        server.add_tool(self.publish, name="rules.publish")

    def _scope(self, policy_id: str) -> None:
        if (
            self.config.allowed_policy_ids is not None
            and policy_id not in self.config.allowed_policy_ids
        ):
            raise DomainError("POLICY_SCOPE_FORBIDDEN", "策略不在此 MCP 入口授权范围", 403)

    def _result(self, value: object) -> JsonObject:
        result = JSON_OBJECT_ADAPTER.validate_python(value)
        check_size(result, self.settings.payload_max_bytes)
        return result

    async def list_rules(
        self,
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=100)] = 30,
    ) -> JsonObject:
        """分页读取当前租户且入口允许的策略；分页数量为 1 至 100。"""
        actor = await self.identity.actor(Permission.READ)
        conditions = [Policy.tenant_id == actor.tenant_id, Policy.deleted_at.is_(None)]
        if self.config.allowed_policy_ids is not None:
            conditions.append(
                Policy.uid.in_(
                    [parse_public_uid(value) for value in self.config.allowed_policy_ids]
                )
            )
        async with self.database.sessions() as session:
            rows = (
                await session.scalars(
                    select(Policy)
                    .where(*conditions)
                    .order_by(Policy.created_at.desc(), Policy.id.desc())
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
            total = await session.scalar(
                select(func.count()).select_from(Policy).where(*conditions)
            )
            return self._result(
                {
                    "items": [
                        PolicyResponse.from_policy(row).model_dump(mode="json") for row in rows
                    ],
                    "total": total,
                }
            )

    async def get_rule(
        self,
        policy_id: str,
        change_id: str | None = None,
        version: Annotated[int | None, Field(ge=1)] = None,
    ) -> JsonObject:
        """读取指定历史版本（省略为当前版本）或同策略候选；version/change_id 互斥。"""
        if version is not None and (change_id is not None or version < 1):
            raise DomainError("INVALID_TOOL_ARGUMENTS", "version 必须为正整数且与 change_id 互斥")
        actor = await self.identity.actor(Permission.READ)
        self._scope(policy_id)
        async with self.database.sessions() as session:
            rules = RuleService(session, self.settings, metrics=self.metrics)
            policy = await rules.get_policy(policy_id, actor)
            if change_id is not None:
                change = await rules.get(change_id, actor)
                if change.policy_id != policy.id:
                    raise DomainError("CHANGE_NOT_FOUND", "候选不属于所选策略", 404)
                return self._result((await rules.project_change(change)).model_dump(mode="json"))
            selected_version = version or policy.active_version
            version_row = (
                await session.scalar(
                    select(PolicyVersion).where(
                        PolicyVersion.policy_id == policy.id,
                        PolicyVersion.version == selected_version,
                    )
                )
                if selected_version
                else None
            )
            if selected_version is not None and version_row is None:
                raise DomainError("VERSION_NOT_FOUND", "指定发布版本不存在", 404)
            return self._result(
                {
                    "version": selected_version,
                    "policy": PolicyResponse.from_policy(policy).model_dump(mode="json"),
                    "bundle": version_row.bundle if version_row else None,
                }
            )

    async def create_draft(self, policy_id: str, command: CreateChangeCommand) -> JsonObject:
        """创建草稿，command 包含 bundle 和 base_version；重试创建可能产生独立候选。"""
        actor = await self.identity.actor(Permission.EDIT)
        self._scope(policy_id)
        async with self.database.sessions() as session:
            rules = RuleService(session, self.settings, metrics=self.metrics)
            result = await rules.create(policy_id, command, actor, origin=ChangeOrigin.MCP_SERVICE)
            return self._result((await rules.project_change(result)).model_dump(mode="json"))

    async def save_draft(self, change_id: str, command: SaveChangeCommand) -> JsonObject:
        """按 expected_revision 保存，旧检查与批准自动作废。"""
        actor = await self.identity.actor(Permission.EDIT)
        async with self.database.sessions() as session:
            rules = RuleService(session, self.settings, metrics=self.metrics)
            self._scope(
                (
                    await rules.get_policy_by_id(
                        (await rules.get(change_id, actor)).policy_id, actor
                    )
                ).uid
            )
            result = await rules.save(change_id, command, actor)
            return self._result((await rules.project_change(result)).model_dump(mode="json"))

    async def check(self, change_id: str, command: CheckCommand) -> JsonObject:
        """编译指定 revision，返回真实检查结果；不将未运行的回放视为通过。"""
        actor = await self.identity.actor(Permission.EDIT)
        async with self.database.sessions() as session:
            rules = RuleService(session, self.settings, metrics=self.metrics)
            self._scope(
                (
                    await rules.get_policy_by_id(
                        (await rules.get(change_id, actor)).policy_id, actor
                    )
                ).uid
            )
            result = await rules.check(change_id, command, actor)
            return self._result((await rules.project_change(result)).model_dump(mode="json"))

    async def diff(self, change_id: str) -> JsonObject:
        """对比候选与权威基线版本，不读取 Git 镜像作为发布事实。"""
        actor = await self.identity.actor(Permission.READ)
        async with self.database.sessions() as session:
            rules = RuleService(session, self.settings, metrics=self.metrics)
            self._scope(
                (
                    await rules.get_policy_by_id(
                        (await rules.get(change_id, actor)).policy_id, actor
                    )
                ).uid
            )
            return self._result(await rules.diff(change_id, actor))

    async def simulate(self, change_id: str, command: SimulationCommand) -> JsonObject:
        """固定候选 revision 后用正式 Runner 模拟，产生 SIMULATION run 和取数证据。"""
        actor = await self.identity.actor(Permission.EXECUTE)
        async with self.database.sessions() as session:
            rules = RuleService(session, self.settings, metrics=self.metrics)
            change = await rules.get(change_id, actor)
            self._scope((await rules.get_policy_by_id(change.policy_id, actor)).uid)
            rules.assert_revision(change, command.expected_revision)
            target = SimulationTarget(
                id=change.uid,
                policy_id=(await rules.get_policy_by_id(change.policy_id, actor)).uid,
                bundle=change.bundle,
                revision=change.revision,
            )
        return self._result(
            await self.simulations.evaluate(
                target, command.inputs, actor, business_id=command.business_id
            )
        )

    async def submit_review(self, change_id: str, command: RevisionCommand) -> JsonObject:
        """提交当前 revision 给人工审核；MCP 没有 approve 工具。"""
        actor = await self.identity.actor(Permission.EDIT)
        async with self.database.sessions() as session:
            rules = RuleService(session, self.settings, metrics=self.metrics)
            self._scope(
                (
                    await rules.get_policy_by_id(
                        (await rules.get(change_id, actor)).policy_id, actor
                    )
                ).uid
            )
            result = await rules.submit_review(change_id, command, actor)
            return self._result((await rules.project_change(result)).model_dump(mode="json"))

    async def publish(self, change_id: str, command: PublishCommand) -> JsonObject:
        """要求真实人工批准与当前版本 CAS；同一 idempotency_key 安全返回已有发布。"""
        actor = await self.identity.actor(Permission.PUBLISH)
        async with self.database.sessions() as session:
            rules = RuleService(session, self.settings, metrics=self.metrics)
            self._scope(
                (
                    await rules.get_policy_by_id(
                        (await rules.get(change_id, actor)).policy_id, actor
                    )
                ).uid
            )
            result = await rules.publish(change_id, command, actor)
            return self._result((await rules.project_publication(result)).model_dump(mode="json"))
