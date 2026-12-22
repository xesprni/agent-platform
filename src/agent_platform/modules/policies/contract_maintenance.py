"""未上线策略契约维护：精确草稿新修订、只读归档与撤销旧生效指针。

本模块不删除策略/运行闭包，不改写发布、审核或消费证据。调用方先停写并
保存受保护备份；plan只读，apply核验同一环境及冻结正文后在短ORM事务中提交。
"""

from __future__ import annotations

import copy
from typing import Final, Literal

from pydantic import Field
from sqlalchemy import select

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.changes.models import Change, ChangeStatus
from agent_platform.modules.changes.schemas import SaveChangeCommand
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.models import Policy, PolicyVersion
from agent_platform.modules.policies.schemas import JsonObject, StrictModel
from agent_platform.modules.runs.models import TERMINAL_STATUSES, Run
from agent_platform.modules.schedules.models import Schedule
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest


class ContractMaintenanceLimits:
    """一次维护的固定对象上限，不提供全库扫描或通配符模式。"""

    MAX_TARGETS: Final = 50
    AUDIT_ACTION: Final = "policy.contract_maintenance"


class ContractMaintenanceScope(StrictModel):
    """显式列出的草稿与旧生效策略；租户来自可信人工身份。"""

    change_ids: list[str] = Field(
        default_factory=list, max_length=ContractMaintenanceLimits.MAX_TARGETS
    )
    deactivate_policy_ids: list[str] = Field(
        default_factory=list, max_length=ContractMaintenanceLimits.MAX_TARGETS
    )
    reason: str = Field(min_length=5, max_length=2000)


class ContractChangeTarget(StrictModel):
    """before是受控可恢复的可变记录，新内容只能来自可证明等价的转换。"""

    id: str
    policy_id: str
    action: Literal["convert", "archive"]
    before: JsonObject
    replacement: JsonObject | None = None


class ContractPolicyTarget(StrictModel):
    """只撤销指针，原发布正文与摘要保留。"""

    id: str
    active_version: int
    version_digest: str
    version_bundle_digest: str


class ContractMaintenanceManifest(StrictModel):
    """需以0600保存并校验摘要；不能把包含旧正文的清单放公开artifact。"""

    maintenance_id: str
    environment_digest: str
    tenant_id: str
    reason: str
    changes: list[ContractChangeTarget] = Field(max_length=ContractMaintenanceLimits.MAX_TARGETS)
    policies: list[ContractPolicyTarget] = Field(max_length=ContractMaintenanceLimits.MAX_TARGETS)


def current_pure_calculation(bundle: JsonObject) -> JsonObject:
    """仅转换无外部来源的旧纯计算，无法证明等价时拒绝而不补造特征。

    旧FEATURE/AGGREGATE共用表达式求值；当前严格绑定要求全部消费者required。
    原表达式、绑定、条件和schema保持，转换后完整编译才可保存新revision。
    """
    version = bundle.get("schema_version")
    if version is not None and (type(version) is not int or version != 1):
        raise DomainError("MAINTENANCE_NOT_LEGACY", "目标不是旧策略契约", 409)
    result = copy.deepcopy(bundle)
    graph = result.get("graph")
    nodes = graph.get("nodes") if isinstance(graph, dict) else None
    if result.get("operations") or not isinstance(nodes, list):
        raise DomainError("MAINTENANCE_CANNOT_INFER", "外部来源或非法图不能自动推断特征事实", 409)
    for node in nodes:
        if not isinstance(node, dict) or node.get("kind") == "data":
            raise DomainError("MAINTENANCE_CANNOT_INFER", "外部来源不能自动转换", 409)
        config = node.get("config", {})
        if not isinstance(config, dict) or config.get("features") or config.get("time_parameters"):
            raise DomainError("MAINTENANCE_CANNOT_INFER", "已有特征声明不能自动改写", 409)
        quality = config.get("quality", {})
        if not isinstance(quality, dict) or quality.get("required", True) is not True:
            raise DomainError("MAINTENANCE_CANNOT_INFER", "可选绑定的旧降级语义不能自动转换", 409)
        if node.get("kind") == "feature":
            node["kind"] = "aggregate"
    result["schema_version"] = 2
    return PolicyCompiler().compile_snapshot(result).bundle.model_dump(mode="json")


def change_backup(row: Change, policy_uid: str) -> JsonObject:
    """只备份本次会改变的字段与身份；不读取凭据或其他业务正文。"""
    return {
        "id": row.uid,
        "policy_id": policy_uid,
        "revision": row.revision,
        "status": row.status,
        "base_version": row.base_version,
        "bundle": row.bundle,
        "content_digest": row.content_digest,
        "check_report": row.check_report,
    }


class PolicyContractMaintenanceService:
    """本机维护窄用例，身份和资源由调用方注入，不启动模型/调度/连接器。"""

    def __init__(self, database: Database, settings: Settings, environment_digest: str) -> None:
        self.database = database
        self.settings = settings
        self.environment_digest = environment_digest

    @staticmethod
    def _authorize(actor: Actor) -> None:
        actor.require(Permission.IDENTITY_MANAGE)
        actor.require(Permission.EDIT)
        if actor.kind != "human":
            raise DomainError("HUMAN_MAINTENANCE_REQUIRED", "维护仅允许可信人工身份", 403)

    async def plan(
        self, scope: ContractMaintenanceScope, actor: Actor
    ) -> ContractMaintenanceManifest:
        """只读精确对象，任何跨租户、重复ID或非旧草稿均中止整份计划。"""
        self._authorize(actor)
        if (
            len(set(scope.change_ids)) != len(scope.change_ids)
            or len(set(scope.deactivate_policy_ids)) != len(scope.deactivate_policy_ids)
            or not (scope.change_ids or scope.deactivate_policy_ids)
        ):
            raise DomainError("MAINTENANCE_SCOPE_INVALID", "维护需要非重复的精确对象清单", 400)
        changes: list[ContractChangeTarget] = []
        policies: list[ContractPolicyTarget] = []
        async with self.database.sessions() as session:
            rows = list(
                await session.scalars(
                    select(Change)
                    .where(
                        Change.tenant_id == actor.tenant_id,
                        Change.uid.in_([parse_public_uid(value) for value in scope.change_ids]),
                    )
                    .order_by(Change.id)
                    .limit(ContractMaintenanceLimits.MAX_TARGETS)
                )
            )
            if len(rows) != len(scope.change_ids):
                raise DomainError("MAINTENANCE_SCOPE_INVALID", "草稿不存在或不属于当前租户", 404)
            policy_uids = {
                key: uid
                for key, uid in await session.execute(
                    select(Policy.id, Policy.uid).where(
                        Policy.id.in_({row.policy_id for row in rows})
                    )
                )
            }
            for row in rows:
                if row.status != ChangeStatus.DRAFT or row.bundle.get("schema_version") == 2:
                    raise DomainError("MAINTENANCE_NOT_LEGACY", "仅处理未发布旧草稿", 409)
                replacement = None
                try:
                    replacement = current_pure_calculation(row.bundle)
                except DomainError as error:
                    if error.code == "MAINTENANCE_NOT_LEGACY":
                        raise
                changes.append(
                    ContractChangeTarget(
                        id=row.uid,
                        policy_id=policy_uids[row.policy_id],
                        action="convert" if replacement is not None else "archive",
                        before=change_backup(row, policy_uids[row.policy_id]),
                        replacement=replacement,
                    )
                )
            for identifier in sorted(scope.deactivate_policy_ids):
                row = await session.scalar(
                    select(Policy).where(
                        Policy.uid == parse_public_uid(identifier),
                        Policy.tenant_id == actor.tenant_id,
                    )
                )
                if row is None or row.active_version is None:
                    raise DomainError(
                        "MAINTENANCE_SCOPE_INVALID", "目标没有可撤销的旧生效版本", 409
                    )
                version = await session.scalar(
                    select(PolicyVersion).where(
                        PolicyVersion.policy_id == row.id,
                        PolicyVersion.tenant_id == actor.tenant_id,
                        PolicyVersion.version == row.active_version,
                    )
                )
                if version is None or version.bundle.get("schema_version") == 2:
                    raise DomainError("MAINTENANCE_NOT_LEGACY", "不能撤销当前契约或缺失的版本", 409)
                policies.append(
                    ContractPolicyTarget(
                        id=row.uid,
                        active_version=row.active_version,
                        version_digest=version.content_digest,
                        version_bundle_digest=digest(version.bundle),
                    )
                )
        return ContractMaintenanceManifest(
            maintenance_id=new_id(),
            environment_digest=self.environment_digest,
            tenant_id=actor.tenant_id,
            reason=scope.reason,
            changes=changes,
            policies=policies,
        )

    async def apply(self, manifest: ContractMaintenanceManifest, actor: Actor) -> JsonObject:
        """宿主已验证备份与停写；锁定/CAS后原子保存六类可变字段和审计。

        同清单重复执行返回已提交回执，摘要不同则拒绝；失败事务不留下部分修订。
        旧Run/Version/Review/Publication、报告、会话均不写入。
        """
        self._authorize(actor)
        if (
            manifest.tenant_id != actor.tenant_id
            or manifest.environment_digest != self.environment_digest
        ):
            raise DomainError("MAINTENANCE_ENVIRONMENT_MISMATCH", "维护租户或环境不匹配", 409)
        manifest_digest = digest(manifest.model_dump(mode="json"))
        async with self.database.sessions.begin() as session:
            policy_ids = sorted(
                {target.policy_id for target in manifest.changes}
                | {target.id for target in manifest.policies}
            )
            policies = {
                row.uid: row
                for row in await session.scalars(
                    select(Policy)
                    .where(
                        Policy.tenant_id == actor.tenant_id,
                        Policy.uid.in_([parse_public_uid(value) for value in policy_ids]),
                    )
                    .order_by(Policy.id)
                    .with_for_update()
                )
            }
            if len(policies) != len(policy_ids):
                raise DomainError("MAINTENANCE_CONFLICT", "策略范围已变化", 409)
            existing = await session.scalar(
                select(AuditRecord).where(
                    AuditRecord.tenant_id == actor.tenant_id,
                    AuditRecord.action == ContractMaintenanceLimits.AUDIT_ACTION,
                    AuditRecord.resource_id == manifest.maintenance_id,
                )
            )
            if existing is not None:
                if existing.payload.get("manifest_digest") != manifest_digest:
                    raise DomainError("MAINTENANCE_MANIFEST_CONFLICT", "维护ID已用于其他清单", 409)
                return {"maintenance_id": manifest.maintenance_id, "already_applied": True}
            active_run = await session.scalar(
                select(Run.id)
                .where(
                    Run.tenant_id == actor.tenant_id,
                    Run.policy_id.in_([row.id for row in policies.values()]),
                    Run.status.not_in(TERMINAL_STATUSES),
                )
                .limit(1)
            )
            enabled_schedule = await session.scalar(
                select(Schedule.id)
                .where(
                    Schedule.tenant_id == actor.tenant_id,
                    Schedule.definition["parameters"]["policy_id"].as_string().in_(policy_ids),
                    Schedule.enabled.is_(True),
                )
                .limit(1)
            )
            if active_run is not None or enabled_schedule is not None:
                raise DomainError("MAINTENANCE_WRITER_ACTIVE", "目标仍有活动运行或启用计划", 409)
            for policy_target in manifest.policies:
                policy_row = policies[policy_target.id]
                version = await session.scalar(
                    select(PolicyVersion).where(
                        PolicyVersion.policy_id == policy_row.id,
                        PolicyVersion.tenant_id == actor.tenant_id,
                        PolicyVersion.version == policy_target.active_version,
                    )
                )
                if (
                    policy_row.active_version != policy_target.active_version
                    or version is None
                    or version.content_digest != policy_target.version_digest
                    or digest(version.bundle) != policy_target.version_bundle_digest
                ):
                    raise DomainError("MAINTENANCE_CONFLICT", "生效版本在计划后变化", 409)
            service = RuleService(session, self.settings, autocommit=False)
            for change_target in manifest.changes:
                change_row = await service.get(change_target.id, actor, lock=True)
                if (
                    digest(change_backup(change_row, change_target.policy_id))
                    != digest(change_target.before)
                    or change_row.status != ChangeStatus.DRAFT
                ):
                    raise DomainError("MAINTENANCE_CONFLICT", "草稿在计划后变化", 409)
                if change_target.action == "convert":
                    replacement = current_pure_calculation(change_row.bundle)
                    if replacement != change_target.replacement:
                        raise DomainError("MAINTENANCE_CONFLICT", "转换结果与冻结清单不同", 409)
                    await service.save(
                        change_row.uid,
                        SaveChangeCommand(
                            expected_revision=change_row.revision, bundle=replacement
                        ),
                        actor,
                    )
                    if any(
                        policies[policy.id].id == change_row.policy_id
                        for policy in manifest.policies
                    ):
                        # 撤销旧生效指针后，新revision必须绑定无生效基线，不能带旧审批。
                        change_row.base_version = None
                    record_audit(
                        session,
                        actor,
                        AuditEvent(
                            action="change.contract_convert",
                            resource_id=change_row.uid,
                            payload={
                                "reason": manifest.reason,
                                "maintenance_id": manifest.maintenance_id,
                                "previous_revision": change_target.before["revision"],
                                "revision": change_row.revision,
                                "digest": change_row.content_digest,
                                "base_version": change_row.base_version,
                            },
                        ),
                    )
                else:
                    change_row.status = ChangeStatus.ARCHIVED
                    record_audit(
                        session,
                        actor,
                        AuditEvent(
                            action="change.archive",
                            resource_id=change_row.uid,
                            payload={
                                "reason": manifest.reason,
                                "digest": change_row.content_digest,
                                "maintenance_id": manifest.maintenance_id,
                            },
                        ),
                    )
            for policy_target in manifest.policies:
                policies[policy_target.id].active_version = None
                record_audit(
                    session,
                    actor,
                    AuditEvent(
                        action="policy.contract_deactivate",
                        resource_id=policy_target.id,
                        payload={
                            "previous_version": policy_target.active_version,
                            "reason": manifest.reason,
                            "maintenance_id": manifest.maintenance_id,
                        },
                    ),
                )
            receipt: JsonObject = {
                "maintenance_id": manifest.maintenance_id,
                "manifest_digest": manifest_digest,
                "reason": manifest.reason,
                "converted": sum(target.action == "convert" for target in manifest.changes),
                "archived": sum(target.action == "archive" for target in manifest.changes),
                "deactivated": len(manifest.policies),
                "history_preserved": True,
            }
            record_audit(
                session,
                actor,
                AuditEvent(
                    action=ContractMaintenanceLimits.AUDIT_ACTION,
                    resource_id=manifest.maintenance_id,
                    payload=receipt,
                ),
            )
            return receipt
