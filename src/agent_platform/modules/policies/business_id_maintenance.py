"""未上线验证策略的业务编号输入升级，不提供普通发布版本编辑入口。

用户已授权直接修改验证发布配置。清单保存精确旧正文，应用时逐行比对并在
同一 ORM 事务更新摘要和审计；不修改 Run、原审批、发布回执或已消费证据。
"""

from __future__ import annotations

import copy
from enum import StrEnum
from typing import Final

from jsonschema import Draft202012Validator
from pydantic import Field, TypeAdapter
from sqlalchemy import select

from agent_platform.bootstrap.database import Database, new_id
from agent_platform.bootstrap.identifiers import parse_public_uid, revision_pairs
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.changes.checks import CheckRequirements
from agent_platform.modules.changes.models import Change, ChangeStatus
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.models import Policy, PolicyVersion
from agent_platform.modules.policies.schemas import JsonObject, StrictModel
from agent_platform.modules.runs.business_identity import BusinessId, BusinessIdLimits
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import check_size, digest
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


class BusinessIdMaintenanceLimits:
    """单批预算和审计类型；不接受全租户通配写入。"""

    MAX_TARGETS: Final = 50
    MAX_MANIFEST_BYTES: Final = 16 * 1024 * 1024
    FIELD: Final = "business_id"
    ACTION: Final = "policy.business_id_maintenance"
    ROOT_COMPOSITION_KEYS: Final = frozenset({"allOf", "anyOf", "oneOf"})


class BusinessIdMaintenanceErrorCode(StrEnum):
    """验证配置维护的稳定错误集合，各入口复用同一协议值。"""

    SCHEMA_CONFLICT = "BUSINESS_ID_SCHEMA_CONFLICT"
    HUMAN_REQUIRED = "HUMAN_MAINTENANCE_REQUIRED"
    SCOPE_INVALID = "MAINTENANCE_SCOPE_INVALID"
    CHANGE_ARCHIVED = "CHANGE_ARCHIVED"
    ENVIRONMENT_MISMATCH = "MAINTENANCE_ENVIRONMENT_MISMATCH"
    CONFLICT = "MAINTENANCE_CONFLICT"
    MANIFEST_CONFLICT = "MAINTENANCE_MANIFEST_CONFLICT"


class BusinessIdSampleScope(StrictModel):
    """显式给验证样例配置编号，不从历史运行或其他字段猜测。"""

    policy_id: str
    business_ids: dict[str, BusinessId] = Field(max_length=BusinessIdMaintenanceLimits.MAX_TARGETS)


class BusinessIdMaintenanceScope(StrictModel):
    """精确的验证版本和候选；租户及操作身份独立注入。"""

    version_ids: list[str] = Field(
        default_factory=list, max_length=BusinessIdMaintenanceLimits.MAX_TARGETS
    )
    change_ids: list[str] = Field(
        default_factory=list, max_length=BusinessIdMaintenanceLimits.MAX_TARGETS
    )
    samples: list[BusinessIdSampleScope] = Field(
        default_factory=list, max_length=BusinessIdMaintenanceLimits.MAX_TARGETS
    )
    reason: str = Field(min_length=5, max_length=2000)


class BusinessIdVersionTarget(StrictModel):
    """版本原文同时作为修改前备份和 CAS 条件，不重新编号。"""

    id: str
    policy_id: str
    version: int
    before_digest: str
    before_bundle: JsonObject
    replacement: JsonObject


class BusinessIdChangeTarget(StrictModel):
    """候选维护创建新修订并清除检查，原审批留在旧修订。"""

    id: str
    policy_id: str
    revision: int
    status: ChangeStatus
    before_digest: str
    before_bundle: JsonObject
    before_check_report: JsonObject | None
    replacement: JsonObject


class BusinessIdRequirementsTarget(StrictModel):
    """固定样例定义的原字段及显式新编号，期望结果不自动更改。"""

    policy_id: str
    before: JsonObject
    replacement: JsonObject
    business_ids: dict[str, BusinessId]


class BusinessIdMaintenanceManifest(StrictModel):
    """含正文的受保护清单，只适用于指定环境和可信租户。"""

    maintenance_id: str
    environment_digest: str
    tenant_id: str
    reason: str
    versions: list[BusinessIdVersionTarget] = Field(
        max_length=BusinessIdMaintenanceLimits.MAX_TARGETS
    )
    changes: list[BusinessIdChangeTarget] = Field(
        max_length=BusinessIdMaintenanceLimits.MAX_TARGETS
    )
    policies: list[BusinessIdRequirementsTarget] = Field(
        default_factory=list, max_length=BusinessIdMaintenanceLimits.MAX_TARGETS
    )


def with_business_id_input(bundle: JsonObject) -> JsonObject:
    """复制并升级对象输入 schema，保留其余原文；不静默升级策略格式。

    当前 v2 包通过完整 Compiler；旧格式仅添加输入说明，仍由既有执行格式门禁
    拒绝运行。无法证明兼容的非对象/引用/组合根或同名异型声明返回明确冲突。
    """
    result = copy.deepcopy(bundle)
    raw_schema = result.get("input_schema", {})
    if not isinstance(raw_schema, dict):
        raise DomainError(
            BusinessIdMaintenanceErrorCode.SCHEMA_CONFLICT, "策略输入必须是对象 schema", 409
        )
    schema = JSON_OBJECT_ADAPTER.validate_python(raw_schema)
    if schema.get("type", "object") != "object" or "$ref" in schema:
        raise DomainError(
            BusinessIdMaintenanceErrorCode.SCHEMA_CONFLICT, "非对象或引用根输入不能自动改写", 409
        )
    if any(keyword in schema for keyword in BusinessIdMaintenanceLimits.ROOT_COMPOSITION_KEYS):
        # 组合分支可能各自禁止额外属性；只在根增加字段不能证明新输入可消费。
        raise DomainError(
            BusinessIdMaintenanceErrorCode.SCHEMA_CONFLICT,
            "组合根输入需要显式调整各分支，不能自动改写",
            409,
        )
    raw_properties = schema.get("properties", {})
    raw_required = schema.get("required", [])
    if not isinstance(raw_properties, dict) or not isinstance(raw_required, list):
        raise DomainError(
            BusinessIdMaintenanceErrorCode.SCHEMA_CONFLICT, "策略输入字段定义无效", 409
        )
    if any(not isinstance(value, str) for value in raw_required):
        raise DomainError(
            BusinessIdMaintenanceErrorCode.SCHEMA_CONFLICT, "输入 required 必须为字段名数组", 409
        )
    properties = JSON_OBJECT_ADAPTER.validate_python(raw_properties)
    field = BusinessIdMaintenanceLimits.FIELD
    existing = properties.get(field)
    if existing is not None and (
        not isinstance(existing, dict) or existing.get("type") != "string"
    ):
        raise DomainError(
            BusinessIdMaintenanceErrorCode.SCHEMA_CONFLICT, "已有业务 ID 定义不是字符串", 409
        )
    declaration: JsonObject = {
        "type": "string",
        "minLength": 1,
        "maxLength": BusinessIdLimits.MAX_LENGTH,
    }
    if isinstance(existing, dict):
        declaration.update(existing)
        minimum = declaration.get("minLength", 1)
        maximum = declaration.get("maxLength", BusinessIdLimits.MAX_LENGTH)
        if type(minimum) is not int or type(maximum) is not int:
            raise DomainError(
                BusinessIdMaintenanceErrorCode.SCHEMA_CONFLICT, "已有业务 ID 长度定义无效", 409
            )
        declaration["minLength"] = max(1, minimum)
        declaration["maxLength"] = min(BusinessIdLimits.MAX_LENGTH, maximum)
        if max(1, minimum) > min(BusinessIdLimits.MAX_LENGTH, maximum):
            raise DomainError(
                BusinessIdMaintenanceErrorCode.SCHEMA_CONFLICT,
                "已有业务 ID 长度与统一边界没有交集",
                409,
            )
    properties[field] = declaration
    schema["type"] = "object"
    schema["properties"] = properties
    schema["required"] = [*raw_required, *([] if field in raw_required else [field])]
    Draft202012Validator.check_schema(schema)
    result["input_schema"] = schema
    if result.get("schema_version") == 2:
        PolicyCompiler().compile_snapshot(result)
    return result


def with_sample_business_ids(requirements: JsonObject, business_ids: dict[str, str]) -> JsonObject:
    """仅替换明确样例的输入编号，原期望结果和门禁保持不变。"""
    parsed = CheckRequirements.model_validate(requirements)
    if set(business_ids) != {sample.id for sample in parsed.fixed_samples}:
        raise DomainError(
            BusinessIdMaintenanceErrorCode.SCOPE_INVALID,
            "必须为该策略全部固定样例明确提供编号",
            400,
        )
    identifiers = TypeAdapter(dict[str, BusinessId]).validate_python(business_ids)
    result = copy.deepcopy(requirements)
    result["fixed_samples"] = [
        sample.model_copy(
            update={
                "inputs": {**sample.inputs, "business_id": identifiers[sample.id]},
            }
        ).model_dump(mode="json")
        for sample in parsed.fixed_samples
    ]
    return result


def _version_selection(value: str) -> tuple[str, int]:
    """版本公开引用使用父UUID和版本号，不暴露版本行键。"""
    try:
        parent, version = value.rsplit(":", 1)
        uid = parse_public_uid(parent)
        number = int(version)
        if uid is None or number < 1:
            raise ValueError
        return uid, number
    except (ValueError, AttributeError):
        raise DomainError(
            BusinessIdMaintenanceErrorCode.SCOPE_INVALID, "版本引用必须为策略UUID:版本号", 400
        ) from None


class PolicyBusinessIdMaintenanceService:
    """仅供受信本机维护调用；不访问外部连接，不伪造人工批准。"""

    def __init__(self, database: Database, environment_digest: str) -> None:
        self.database = database
        self.environment_digest = environment_digest

    @staticmethod
    def _authorize(actor: Actor) -> None:
        actor.require(Permission.IDENTITY_MANAGE)
        actor.require(Permission.EDIT)
        if actor.kind != "human":
            raise DomainError(
                BusinessIdMaintenanceErrorCode.HUMAN_REQUIRED, "验证维护仅允许可信人工身份", 403
            )

    async def plan(
        self, scope: BusinessIdMaintenanceScope, actor: Actor
    ) -> BusinessIdMaintenanceManifest:
        """只读生成精确清单；跨租户、重复 ID 和归档候选均拒绝。"""
        self._authorize(actor)
        sample_policy_ids = [sample.policy_id for sample in scope.samples]
        if (
            not (scope.version_ids or scope.change_ids or scope.samples)
            or len(set(scope.version_ids)) != len(scope.version_ids)
            or len(set(scope.change_ids)) != len(scope.change_ids)
            or len(set(sample_policy_ids)) != len(sample_policy_ids)
        ):
            raise DomainError(
                BusinessIdMaintenanceErrorCode.SCOPE_INVALID, "需要非重复的精确验证配置 ID", 400
            )
        versions: list[BusinessIdVersionTarget] = []
        changes: list[BusinessIdChangeTarget] = []
        policies: list[BusinessIdRequirementsTarget] = []
        async with self.database.sessions() as session:
            version_rows = list(
                await session.scalars(
                    select(PolicyVersion)
                    .join(Policy, Policy.id == PolicyVersion.policy_id)
                    .where(
                        PolicyVersion.tenant_id == actor.tenant_id,
                        Policy.tenant_id == actor.tenant_id,
                        revision_pairs(
                            Policy.uid,
                            PolicyVersion.version,
                            [_version_selection(value) for value in scope.version_ids],
                        ),
                    )
                    .order_by(PolicyVersion.id)
                )
            )
            change_rows = list(
                await session.scalars(
                    select(Change)
                    .where(
                        Change.tenant_id == actor.tenant_id,
                        Change.uid.in_([parse_public_uid(value) for value in scope.change_ids]),
                    )
                    .order_by(Change.id)
                )
            )
            if len(version_rows) != len(scope.version_ids) or len(change_rows) != len(
                scope.change_ids
            ):
                raise DomainError(
                    BusinessIdMaintenanceErrorCode.SCOPE_INVALID, "配置不存在或不属于当前租户", 404
                )
            policy_uids = {
                key: uid
                for key, uid in await session.execute(
                    select(Policy.id, Policy.uid).where(
                        Policy.id.in_(
                            {row.policy_id for row in version_rows}
                            | {row.policy_id for row in change_rows}
                        )
                    )
                )
            }
            for version in version_rows:
                replacement = with_business_id_input(version.bundle)
                if replacement != version.bundle:
                    versions.append(
                        BusinessIdVersionTarget(
                            id=f"{policy_uids[version.policy_id]}:{version.version}",
                            policy_id=policy_uids[version.policy_id],
                            version=version.version,
                            before_digest=version.content_digest,
                            before_bundle=version.bundle,
                            replacement=replacement,
                        )
                    )
            for change in change_rows:
                if change.status == ChangeStatus.ARCHIVED:
                    raise DomainError(
                        BusinessIdMaintenanceErrorCode.CHANGE_ARCHIVED,
                        "归档候选不参与输入维护",
                        409,
                    )
                replacement = with_business_id_input(change.bundle)
                if replacement != change.bundle:
                    changes.append(
                        BusinessIdChangeTarget(
                            id=change.uid,
                            policy_id=policy_uids[change.policy_id],
                            revision=change.revision,
                            status=ChangeStatus(change.status),
                            before_digest=change.content_digest,
                            before_bundle=change.bundle,
                            before_check_report=change.check_report,
                            replacement=replacement,
                        )
                    )
            sample_rows = {
                row.uid: row
                for row in await session.scalars(
                    select(Policy).where(
                        Policy.tenant_id == actor.tenant_id,
                        Policy.uid.in_([parse_public_uid(value) for value in sample_policy_ids]),
                    )
                )
            }
            if len(sample_rows) != len(sample_policy_ids):
                raise DomainError(
                    BusinessIdMaintenanceErrorCode.SCOPE_INVALID, "样例策略不属于当前租户", 404
                )
            for sample_scope in scope.samples:
                policy = sample_rows[sample_scope.policy_id]
                before = JSON_OBJECT_ADAPTER.validate_python(policy.check_requirements or {})
                replacement = with_sample_business_ids(before, sample_scope.business_ids)
                if replacement != before:
                    policies.append(
                        BusinessIdRequirementsTarget(
                            policy_id=policy.uid,
                            before=before,
                            replacement=replacement,
                            business_ids=sample_scope.business_ids,
                        )
                    )
        manifest = BusinessIdMaintenanceManifest(
            maintenance_id=new_id(),
            environment_digest=self.environment_digest,
            tenant_id=actor.tenant_id,
            reason=scope.reason,
            versions=versions,
            changes=changes,
            policies=policies,
        )
        check_size(manifest.model_dump(mode="json"), BusinessIdMaintenanceLimits.MAX_MANIFEST_BYTES)
        return manifest

    async def apply(self, manifest: BusinessIdMaintenanceManifest, actor: Actor) -> JsonObject:
        """宿主已保存清单后，锁定/CAS 并原子修改配置和审计；同清单可重读。

        已发布版本仅在本次验证授权下原位更新。候选新 revision 退回 DRAFT，
        原审批和发布回执保持原文；任何漂移使整笔事务回滚。
        """
        self._authorize(actor)
        if (
            manifest.tenant_id != actor.tenant_id
            or manifest.environment_digest != self.environment_digest
        ):
            raise DomainError(
                BusinessIdMaintenanceErrorCode.ENVIRONMENT_MISMATCH, "维护租户或环境不匹配", 409
            )
        check_size(manifest.model_dump(mode="json"), BusinessIdMaintenanceLimits.MAX_MANIFEST_BYTES)
        manifest_digest = digest(manifest.model_dump(mode="json"))
        async with self.database.sessions.begin() as session:
            policy_ids = sorted(
                {target.policy_id for target in manifest.versions}
                | {target.policy_id for target in manifest.changes}
                | {target.policy_id for target in manifest.policies}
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
                raise DomainError(BusinessIdMaintenanceErrorCode.CONFLICT, "策略范围已变化", 409)
            existing = await session.scalar(
                select(AuditRecord).where(
                    AuditRecord.tenant_id == actor.tenant_id,
                    AuditRecord.action == BusinessIdMaintenanceLimits.ACTION,
                    AuditRecord.resource_id == manifest.maintenance_id,
                )
            )
            if existing is not None:
                if existing.payload.get("manifest_digest") != manifest_digest:
                    raise DomainError(
                        BusinessIdMaintenanceErrorCode.MANIFEST_CONFLICT,
                        "维护 ID 已用于其他内容",
                        409,
                    )
                return {**existing.payload, "already_applied": True}
            version_rows = {
                f"{next(uid for uid, policy in policies.items() if policy.id == row.policy_id)}:{row.version}": row
                for row in await session.scalars(
                    select(PolicyVersion)
                    .where(
                        PolicyVersion.tenant_id == actor.tenant_id,
                        revision_pairs(
                            PolicyVersion.policy_id,
                            PolicyVersion.version,
                            [
                                (policies[target.policy_id].id, target.version)
                                for target in manifest.versions
                            ],
                        ),
                    )
                    .order_by(PolicyVersion.id)
                    .with_for_update()
                )
            }
            change_rows = {
                row.uid: row
                for row in await session.scalars(
                    select(Change)
                    .where(
                        Change.tenant_id == actor.tenant_id,
                        Change.uid.in_(
                            [parse_public_uid(target.id) for target in manifest.changes]
                        ),
                    )
                    .order_by(Change.id)
                    .with_for_update()
                )
            }
            for version_target in manifest.versions:
                version = version_rows.get(version_target.id)
                if (
                    version is None
                    or version.policy_id != policies[version_target.policy_id].id
                    or version.version != version_target.version
                    or version.content_digest != version_target.before_digest
                    or version.bundle != version_target.before_bundle
                    or with_business_id_input(version.bundle) != version_target.replacement
                ):
                    raise DomainError(
                        BusinessIdMaintenanceErrorCode.CONFLICT, "发布版本在计划后变化", 409
                    )
                version.bundle = version_target.replacement
                version.content_digest = digest(version_target.replacement)
            for change_target in manifest.changes:
                change = change_rows.get(change_target.id)
                if (
                    change is None
                    or change.policy_id != policies[change_target.policy_id].id
                    or change.revision != change_target.revision
                    or change.status != change_target.status
                    or change.content_digest != change_target.before_digest
                    or change.bundle != change_target.before_bundle
                    or change.check_report != change_target.before_check_report
                    or with_business_id_input(change.bundle) != change_target.replacement
                ):
                    raise DomainError(
                        BusinessIdMaintenanceErrorCode.CONFLICT, "候选在计划后变化", 409
                    )
                change.bundle = change_target.replacement
                change.content_digest = digest(change_target.replacement)
                change.revision += 1
                change.status = ChangeStatus.DRAFT
                change.check_report = None
            for requirements_target in manifest.policies:
                policy = policies[requirements_target.policy_id]
                if (policy.check_requirements or {}) != requirements_target.before:
                    raise DomainError(
                        BusinessIdMaintenanceErrorCode.CONFLICT, "固定样例在计划后变化", 409
                    )
                if (
                    with_sample_business_ids(
                        requirements_target.before, requirements_target.business_ids
                    )
                    != requirements_target.replacement
                ):
                    raise DomainError(
                        BusinessIdMaintenanceErrorCode.CONFLICT, "样例变更超出明确编号范围", 409
                    )
                policy.check_requirements = requirements_target.replacement
            receipt: JsonObject = {
                "maintenance_id": manifest.maintenance_id,
                "manifest_digest": manifest_digest,
                "reason": manifest.reason,
                "versions_updated": len(manifest.versions),
                "changes_updated": len(manifest.changes),
                "already_applied": False,
                "sample_policies_updated": len(manifest.policies),
                "version_digests": {
                    target.id: {
                        "before": target.before_digest,
                        "after": digest(target.replacement),
                    }
                    for target in manifest.versions
                },
                "change_digests": {
                    target.id: {
                        "before": target.before_digest,
                        "after": digest(target.replacement),
                    }
                    for target in manifest.changes
                },
            }
            record_audit(
                session,
                actor,
                AuditEvent(
                    action=BusinessIdMaintenanceLimits.ACTION,
                    resource_id=manifest.maintenance_id,
                    payload=receipt,
                ),
            )
            return receipt
