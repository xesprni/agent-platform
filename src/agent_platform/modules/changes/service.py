"""RuleService 统一草稿与人工审核发布链路，HTTP/Agent/MCP 复用。"""

import asyncio
import difflib
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import new_id, utcnow
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.changes.checks import (
    CheckEvidence,
    CheckRequirements,
    CheckStatus,
    EvidenceChecker,
)
from agent_platform.modules.changes.models import (
    Change,
    ChangeOrigin,
    ChangeStatus,
    Publication,
    Review,
    ReviewDecision,
)
from agent_platform.modules.changes.rollout import PolicyTrafficService
from agent_platform.modules.changes.schemas import (
    CheckCommand,
    CreateChangeCommand,
    CreatePolicyCommand,
    DeletePolicyCommand,
    PublishCommand,
    RejectCommand,
    RestorePolicyCommand,
    RevisionCommand,
    RollbackCommand,
    SaveChangeCommand,
)
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.contract_version import require_current_policy
from agent_platform.modules.policies.fallback_validation import validate_fallback_configuration
from agent_platform.modules.policies.lifecycle import require_policy_available
from agent_platform.modules.policies.models import Policy, PolicyVersion
from agent_platform.modules.policies.schemas import PolicyBundle
from agent_platform.modules.policies.traffic import (
    RolloutAction,
    StartRolloutCommand,
    UpdateRolloutCommand,
)
from agent_platform.shared.contracts import DomainError, InputRejectedError
from agent_platform.shared.input_validation import InputValidation
from agent_platform.shared.json import digest
from agent_platform.shared.observability.contracts import (
    ConflictReason,
    MetricName,
    MetricsRecorder,
    Observation,
    PublicationAction,
    PublicationLabels,
)
from agent_platform.shared.observability.registry import NullMetrics

if TYPE_CHECKING:
    from agent_platform.modules.changes.read_models import ChangeResponse, PublicationResponse


class RuleService:
    """短事务修改状态；编译在锁外执行，提交前重新检查 revision/digest。"""

    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        *,
        autocommit: bool = True,
        metrics: MetricsRecorder | None = None,
    ) -> None:
        self.metrics = metrics if metrics is not None else NullMetrics()
        self.session = session
        self.settings = settings
        self.autocommit = autocommit

    async def _commit(self) -> None:
        """工具副作用收据可与业务共事务；调用方负责最外层提交与回滚。"""
        if self.autocommit:
            await self.session.commit()
        else:
            await self.session.flush()

    async def _release_read_transaction(self) -> None:
        """独立调用释放读事务；参与工具事务时不得回滚上层收据或锁。"""
        if self.autocommit:
            await self.session.rollback()

    async def get_policy(self, policy_id: str, actor: Actor, *, lock: bool = False) -> Policy:
        """租户过滤先于资源返回；不存在与越权返回相同错误。"""
        actor.require(Permission.READ)
        query = select(Policy).where(
            Policy.uid == parse_public_uid(policy_id), Policy.tenant_id == actor.tenant_id
        )
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        row = await self.session.scalar(query)
        if row is None:
            raise DomainError("NOT_FOUND", "策略不存在", 404)
        return row

    async def get_policy_by_id(self, policy_id: int, actor: Actor, *, lock: bool = False) -> Policy:
        """使用已解析的内部键读取父策略，仍复核可信租户。"""
        actor.require(Permission.READ)
        query = select(Policy).where(Policy.id == policy_id, Policy.tenant_id == actor.tenant_id)
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        row = await self.session.scalar(query)
        if row is None:
            raise DomainError("NOT_FOUND", "策略不存在", 404)
        return row

    async def require_policy_by_id(
        self, policy_id: int, actor: Actor, *, lock: bool = False
    ) -> Policy:
        """内部关联的新操作与软删除共用同一父行锁。"""
        policy = await self.get_policy_by_id(policy_id, actor, lock=lock)
        require_policy_available(policy)
        return policy

    async def require_policy(self, policy_id: str, actor: Actor, *, lock: bool = False) -> Policy:
        """新操作读取当前入口；与删除同锁，历史读取继续使用get_policy。"""
        policy = await self.get_policy(policy_id, actor, lock=lock)
        require_policy_available(policy)
        return policy

    async def delete_policy(
        self, policy_id: str, command: DeletePolicyCommand, actor: Actor
    ) -> Policy:
        """按所见生效指针软删并审计，不改版本/候选/运行；同CAS重试不重复审计。"""
        actor.require(Permission.EDIT)
        policy = await self.get_policy(policy_id, actor, lock=True)
        if policy.active_version != command.expected_active_version:
            raise DomainError("REVISION_CONFLICT", "策略生效版本已变化，请刷新后重新确认", 409)
        if policy.deleted_at is None:
            PolicyTrafficService.require_idle(policy)
            policy.deleted_at = utcnow()
            record_audit(
                self.session,
                actor,
                AuditEvent(
                    action="policy.delete",
                    resource_id=policy.uid,
                    payload={
                        "expected_active_version": command.expected_active_version,
                        "reason": command.reason,
                    },
                ),
            )
        await self._commit()
        return policy

    async def restore_policy(
        self, policy_id: str, command: RestorePolicyCommand, actor: Actor
    ) -> Policy:
        """在父策略行锁内恢复软删入口，版本、候选和历史运行保持不变。"""
        actor.require(Permission.EDIT)
        policy = await self.get_policy(policy_id, actor, lock=True)
        if policy.active_version != command.expected_active_version:
            raise DomainError("REVISION_CONFLICT", "策略生效版本已变化，请刷新后重新确认", 409)
        if policy.deleted_at is not None:
            policy.deleted_at = None
            policy.lifecycle_revision += 1
            record_audit(
                self.session,
                actor,
                AuditEvent(
                    action="policy.restore",
                    resource_id=policy.uid,
                    payload={
                        "expected_active_version": command.expected_active_version,
                        "revision": policy.lifecycle_revision,
                        "reason": command.reason,
                    },
                ),
            )
        await self._commit()
        return policy

    async def create_policy(self, command: CreatePolicyCommand, actor: Actor) -> Policy:
        """建立场景入口；同租户场景已占用时在写入前拒绝，未发布不可线上执行。

        唯一键也保留已软删策略，因此预检不排除软删行。并发插入或提交失败
        仍交由原事务失败路径处理，不能据唯一约束异常推断本次调用尚未执行。
        """
        actor.require(Permission.EDIT)
        InputValidation.check_size(command.model_dump(mode="json"), self.settings.payload_max_bytes)
        uid = new_id()
        scenario = command.scenario or f"workflow-{uid}"
        occupied = await self.session.scalar(
            select(Policy.id)
            .where(Policy.tenant_id == actor.tenant_id, Policy.scenario == scenario)
            .limit(1)
        )
        if occupied is not None:
            raise InputRejectedError(
                "POLICY_SCENARIO_CONFLICT",
                "当前租户的策略场景标识已被占用",
                409,
                correction="本次尚未创建策略；核对当前授权策略目录或选择未使用的scenario，不要重做此前成功创建，也不要自动切换会话绑定",
            )
        policy = Policy(
            tenant_id=actor.tenant_id, uid=uid, scenario=scenario,
            **command.model_dump(mode="json", exclude={"scenario"}),
        )
        self.session.add(policy)
        await self.session.flush()
        record_audit(
            self.session, actor, AuditEvent(action="policy.create", resource_id=policy.uid)
        )
        await self._commit()
        return policy

    async def get(self, change_id: str, actor: Actor, *, lock: bool = False) -> Change:
        """返回本租户候选；lock 用于短状态变更事务。"""
        actor.require(Permission.READ)
        query = select(Change).where(
            Change.uid == parse_public_uid(change_id), Change.tenant_id == actor.tenant_id
        )
        row = await self.session.scalar(query)
        if row is None:
            raise DomainError("NOT_FOUND", "候选不存在", 404)
        if lock:
            # 所有新候选修改先锁父策略，再锁候选，避免与删除/发布锁序相反。
            await self.require_policy_by_id(row.policy_id, actor, lock=True)
            locked = await self.session.scalar(
                query.with_for_update().execution_options(populate_existing=True)
            )
            if locked is None:
                raise DomainError("NOT_FOUND", "候选不存在", 404)
            return locked
        return row

    async def create(
        self,
        policy_id: str,
        command: CreateChangeCommand,
        actor: Actor,
        *,
        origin: ChangeOrigin | None = None,
    ) -> Change:
        """保存尚未校验的草稿，保留编辑中不完整内容；发布检查严格执行。"""
        actor.require(Permission.EDIT)
        policy = await self.require_policy(policy_id, actor, lock=True)
        if command.base_version != policy.active_version:
            raise InputRejectedError(
                "BASE_VERSION_CONFLICT",
                "策略版本已变化，请重新读取",
                409,
                correction="本次未创建草稿。先读取授权策略当前生效版本，重新确认创建基线；不要重放已成功操作。",
            )
        InputValidation.check_size(command.bundle, self.settings.payload_max_bytes)
        bundle = self._normalize_bundle(command.bundle)
        await self._validate_llm_draft(bundle, actor)
        await self._validate_kafka_inputs(bundle, policy.id, actor, allow_incomplete=True)
        change = Change(
            tenant_id=actor.tenant_id,
            policy_id=policy.id,
            bundle=bundle,
            base_version=command.base_version,
            content_digest=digest(bundle),
            created_by=actor.internal_id,
            origin=origin
            or (ChangeOrigin.HUMAN_UI if actor.kind == "human" else ChangeOrigin.API_SERVICE),
        )
        self.session.add(change)
        await self.session.flush()
        record_audit(
            self.session, actor, AuditEvent(action="change.create", resource_id=change.uid)
        )
        await self._commit()
        return change

    @staticmethod
    def _normalize_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
        """合法候选填充 schema 默认值，确保审批/引擎摘要相同；未完成草稿仍可保存。"""
        try:
            require_current_policy(bundle)
        except DomainError as error:
            raise InputRejectedError(error.code, error.message, error.status_code) from error
        # 未完成图仍可保存，但显式启用的兜底必须符合输出契约，不能被下面的容错吞掉。
        validate_fallback_configuration(bundle)
        try:
            return PolicyBundle.model_validate(bundle).model_dump(mode="json")
        except ValueError:
            return bundle

    @staticmethod
    def assert_revision(change: Change, expected_revision: int) -> None:
        """在写入或模拟受理前检查修订及状态，真实 CAS 冲突仍须停止。

        发布/归档拒绝发生在业务写入前，允许工具向模型说明只读限制；
        调用方事务必须先退出，不能绕过回滚或把已执行后的失败转为输入反馈。
        """
        if change.revision != expected_revision:
            raise DomainError("REVISION_CONFLICT", "草稿已被修改，请重新读取", 409)
        if change.status == ChangeStatus.PUBLISHED:
            raise InputRejectedError(
                "CHANGE_PUBLISHED",
                "已发布候选不可再修改",
                409,
                correction=(
                    "当前候选已发布，本次修改未执行。可读取该候选并说明限制；"
                    "请用户在页面创建或选择可编辑草稿后开启对应会话。"
                    "不要原样重试、自动切换当前会话绑定候选或修改已发布内容。"
                ),
            )
        if change.status == ChangeStatus.ARCHIVED:
            raise InputRejectedError(
                "CHANGE_ARCHIVED",
                "已归档候选仅保留历史读取",
                409,
                correction=(
                    "当前候选已归档，本次修改未执行。可读取历史内容并说明限制；"
                    "请用户在页面创建或选择可编辑草稿后开启对应会话。"
                    "不要原样重试、自动切换当前会话绑定候选或恢复已归档内容。"
                ),
            )

    async def save(self, change_id: str, command: SaveChangeCommand, actor: Actor) -> Change:
        """修改内容必定作废检查和审批；历史 Review 保留作审计。"""
        actor.require(Permission.EDIT)
        InputValidation.check_size(command.bundle, self.settings.payload_max_bytes)
        bundle = self._normalize_bundle(command.bundle)
        await self._validate_llm_draft(bundle, actor)
        change = await self.get(change_id, actor, lock=True)
        self.assert_revision(change, command.expected_revision)
        await self._validate_kafka_inputs(bundle, change.policy_id, actor, allow_incomplete=True)
        change.bundle = bundle
        change.content_digest = digest(bundle)
        change.revision += 1
        change.check_report = None
        change.status = ChangeStatus.DRAFT
        record_audit(
            self.session,
            actor,
            AuditEvent(
                action="change.save",
                resource_id=change.uid,
                payload={"revision": change.revision, "digest": change.content_digest},
            ),
        )
        await self._commit()
        return change

    async def check(
        self, change_id: str, command: RevisionCommand | CheckCommand, actor: Actor
    ) -> Change:
        """真实编译检查；尚未执行的回放明确标为 NOT_RUN，不冒充通过。"""
        actor.require(Permission.EDIT)
        candidate = await self.get(change_id, actor)
        self.assert_revision(candidate, command.expected_revision)
        require_current_policy(candidate.bundle)
        if candidate.status != ChangeStatus.DRAFT:
            raise InputRejectedError(
                "DRAFT_REQUIRED", "送审后不能替换检查报告，请保存新草稿后重检", 409
            )
        evidence = CheckEvidence.model_validate(command.model_dump(exclude={"expected_revision"}))
        policy = await self.require_policy_by_id(candidate.policy_id, actor)
        requirements = CheckRequirements.model_validate(policy.check_requirements or {})
        bundle_data, candidate_digest = candidate.bundle, candidate.content_digest
        input_policy_id = policy.id
        await self._release_read_transaction()
        checks: list[dict[str, Any]] = []
        try:
            bundle = PolicyBundle.model_validate(bundle_data)
            await asyncio.to_thread(PolicyCompiler().compile, bundle)
            await self._validate_connections(bundle_data, actor)
            await self._validate_kafka_inputs(bundle_data, input_policy_id, actor)
            checks.append(
                {
                    "name": "compile",
                    "required": True,
                    "status": "PASSED",
                    "message": "图、规则与依赖检查通过",
                }
            )
        except (DomainError, ValueError) as exc:
            checks.append(
                {
                    "name": "compile",
                    "required": True,
                    "status": "FAILED",
                    "message": exc.message
                    if isinstance(exc, DomainError)
                    else "候选 schema 或规则定义不合法",
                }
            )
        change = await self.get(change_id, actor, lock=True)
        self.assert_revision(change, command.expected_revision)
        if change.content_digest != candidate_digest:
            raise DomainError("REVISION_CONFLICT", "校验期间内容变化", 409)
        if change.status != ChangeStatus.DRAFT:
            raise DomainError("DRAFT_REQUIRED", "校验期间草稿已送审", 409)
        checks.extend(
            await EvidenceChecker(self.session).inspect(change, requirements, evidence, actor)
        )
        change.check_report = {
            "content_digest": candidate_digest,
            "revision": change.revision,
            "base_version": change.base_version,
            "requirements_digest": digest(requirements.model_dump(mode="json")),
            "passed": all(
                item["status"] == CheckStatus.PASSED for item in checks if item.get("required")
            ),
            "checks": checks,
            "evidence": evidence.model_dump(mode="json"),
            "runtime": "policy-v2",
        }
        record_audit(
            self.session,
            actor,
            AuditEvent(
                action="change.check",
                resource_id=change.uid,
                payload={
                    "revision": change.revision,
                    "report_digest": digest(change.check_report),
                    "passed": change.check_report["passed"],
                },
            ),
        )
        await self._commit()
        return change

    async def _validate_kafka_inputs(
        self, bundle: object, policy_id: int, actor: Actor, *, allow_incomplete: bool = False
    ) -> None:
        """各候选入口共用消息来源验证，不建立第二套发布审批路径。"""
        from agent_platform.modules.kafka_triggers.input_sources import KafkaInputSourceService

        await KafkaInputSourceService(self.session, self.settings).validate_bundle(
            bundle, policy_id, actor, allow_incomplete=allow_incomplete
        )

    async def _validate_llm_draft(self, bundle: dict[str, Any], actor: Actor) -> None:
        """草稿可不完整，但显式工具准入和固定资源不能通过导入绕过。"""
        from agent_platform.modules.policies.llm.assets import PolicyLlmAssets
        from agent_platform.modules.policies.llm.validation import draft_llm_selection

        selection = draft_llm_selection(bundle)
        await PolicyLlmAssets(self.session, self.settings).validate_dependencies(selection, actor)

    async def _validate_connections(self, bundle: dict[str, Any], actor: Actor) -> None:
        """固定外部连接及名单字段必须由本租户服务登记，不能由模型伪造依赖。"""
        from agent_platform.modules.connections.service import ConnectionService
        from agent_platform.modules.lists.service import ListService
        from agent_platform.modules.policies.llm.assets import PolicyLlmAssets
        from agent_platform.modules.workflows.knowledge import validate_knowledge_references

        policy_bundle = PolicyBundle.model_validate(bundle)
        await PolicyLlmAssets(self.session, self.settings).validate_bundle(policy_bundle, actor)
        await validate_knowledge_references(self.session, policy_bundle, actor)
        from agent_platform.modules.deliveries.destination_binding import DestinationBindings

        await DestinationBindings.validate(self.session, bundle, actor.tenant_id)
        connections = ConnectionService(self.session, self.settings)
        for snapshot in bundle.get("connections", {}).values():
            await connections.validate_snapshot(snapshot, actor)
        lists = ListService(self.session, autocommit=False)
        for binding in policy_bundle.list_bindings.values():
            await lists.validate_binding(binding, actor)

    async def _require_checked(self, change: Change, actor: Actor) -> None:
        """校验报告必须属于当前内容、基线和门禁，不接受仅 passed 为真的旧报告。"""
        require_current_policy(change.bundle)
        policy = await self.get_policy_by_id(change.policy_id, actor)
        requirements = CheckRequirements.model_validate(policy.check_requirements or {})
        report = change.check_report
        if (
            not report
            or not report.get("passed")
            or report.get("content_digest") != change.content_digest
            or report.get("revision") != change.revision
            or report.get("base_version") != change.base_version
            or report.get("requirements_digest") != digest(requirements.model_dump(mode="json"))
        ):
            raise InputRejectedError(
                "CHECK_REQUIRED",
                "必须对当前候选完成校验",
                409,
                correction="先检查当前候选的校验报告；未通过的门禁须如实说明并等待补齐，不自动发布或绕过人工审核。",
            )

    async def submit_review(self, change_id: str, command: RevisionCommand, actor: Actor) -> Change:
        """冻结待审核内容；再修改将撤销此次审核状态。"""
        actor.require(Permission.EDIT)
        change = await self.get(change_id, actor, lock=True)
        self.assert_revision(change, command.expected_revision)
        await self._require_checked(change, actor)
        if change.status != ChangeStatus.DRAFT:
            raise InputRejectedError("INVALID_STATE", "只有草稿可以送审", 409)
        change.status = ChangeStatus.IN_REVIEW
        record_audit(
            self.session, actor, AuditEvent(action="change.submit_review", resource_id=change.uid)
        )
        await self._commit()
        return change

    async def approve(self, change_id: str, command: RevisionCommand, actor: Actor) -> Change:
        """只能从真实人工入口调用；服务身份、Agent 工具不能批准。"""
        actor.require(Permission.REVIEW)
        if actor.kind != "human":
            raise DomainError("HUMAN_REVIEW_REQUIRED", "此操作必须由人工用户完成", 403)
        change = await self.get(change_id, actor, lock=True)
        self.assert_revision(change, command.expected_revision)
        await self._require_checked(change, actor)
        if change.status != ChangeStatus.IN_REVIEW:
            raise DomainError("INVALID_STATE", "候选未进入待审核状态", 409)
        self.session.add(
            Review(
                change_id=change.id,
                revision=change.revision,
                content_digest=change.content_digest,
                base_version=change.base_version,
                report_digest=digest(change.check_report),
                decision=ReviewDecision.APPROVE,
                reviewer_id=actor.internal_id,
            )
        )
        change.status = ChangeStatus.APPROVED
        record_audit(
            self.session,
            actor,
            AuditEvent(
                action="change.approve",
                resource_id=change.uid,
                payload={"revision": change.revision, "digest": change.content_digest},
            ),
        )
        await self._commit()
        return change

    async def reject(self, change_id: str, command: RejectCommand, actor: Actor) -> Change:
        """人工拒绝保留精确审核事实，递增 revision 回草稿，不能复用被拒报告或批准。"""
        actor.require(Permission.REVIEW)
        if actor.kind != "human":
            raise DomainError("HUMAN_REVIEW_REQUIRED", "此操作必须由人工用户完成", 403)
        change = await self.get(change_id, actor, lock=True)
        self.assert_revision(change, command.expected_revision)
        if change.status != ChangeStatus.IN_REVIEW:
            raise DomainError("INVALID_STATE", "只能拒绝待审核候选", 409)
        require_current_policy(change.bundle)
        self.session.add(
            Review(
                change_id=change.id,
                revision=change.revision,
                content_digest=change.content_digest,
                base_version=change.base_version,
                report_digest=digest(change.check_report),
                decision=ReviewDecision.REJECT,
                reason=command.reason,
                reviewer_id=actor.internal_id,
            )
        )
        record_audit(
            self.session,
            actor,
            AuditEvent(
                action="change.reject",
                resource_id=change.uid,
                payload={"revision": change.revision, "reason": command.reason},
            ),
        )
        change.status = ChangeStatus.DRAFT
        change.revision += 1
        change.check_report = None
        await self._commit()
        return change

    def _observe_conflict(self, action: PublicationAction, error: DomainError) -> None:
        """仅固定错误码映射为低基数标签，不保存异常正文或候选标识。"""
        reasons = {
            "BASE_VERSION_CONFLICT": ConflictReason.BASE_VERSION,
            "REVISION_CONFLICT": ConflictReason.REVISION,
            "IDEMPOTENCY_CONFLICT": ConflictReason.IDEMPOTENCY,
        }
        reason = reasons.get(error.code)
        if reason is not None:
            self.metrics.observe(
                Observation(
                    name=MetricName.PUBLICATION_CONFLICTS,
                    labels=PublicationLabels(action=action, reason=reason),
                )
            )

    async def _existing_publication(
        self, key: str, request_digest: str, actor: Actor
    ) -> Publication | None:
        row = await self.session.scalar(
            select(Publication).where(
                Publication.tenant_id == actor.tenant_id, Publication.idempotency_key == key
            )
        )
        if row and row.request_digest != request_digest:
            raise DomainError("IDEMPOTENCY_CONFLICT", "幂等键已用于其他发布请求", 409)
        return row

    async def _reserve_publication(self, receipt: Publication, actor: Actor) -> None:
        """先占用租户内的幂等键；不同策略行锁并不互斥，同键异命令仍返回 409。"""
        try:
            async with self.session.begin_nested():
                self.session.add(receipt)
                await self.session.flush()
        except IntegrityError:
            # 同一命令在同一父策略锁下已重读；这里仅转换跨策略的键冲突。
            await self._existing_publication(receipt.idempotency_key, receipt.request_digest, actor)
            raise

    async def _preflight_publication(
        self, bundle: dict[str, Any], policy_id: int, actor: Actor
    ) -> None:
        """在获取发布锁前编译固定快照并验证当前依赖，最终事务再核对修订。"""
        await self._release_read_transaction()
        await asyncio.to_thread(PolicyCompiler().compile, PolicyBundle.model_validate(bundle))
        await self._validate_connections(bundle, actor)
        await self._validate_kafka_inputs(bundle, policy_id, actor)

    async def publish(self, change_id: str, command: PublishCommand, actor: Actor) -> Publication:
        """记录实际发布冲突尝试；失败不代表事务提交，幂等成功不增加冲突数。"""
        try:
            return await self._publish(change_id, command, actor)
        except DomainError as error:
            self._observe_conflict(PublicationAction.PUBLISH, error)
            raise

    async def start_rollout(
        self, change_id: str, command: StartRolloutCommand, actor: Actor
    ) -> Publication:
        """冻结已人工批准的确切修订，启动部分线上流量；稳定指针继续指向基线。"""
        return await self._publish(change_id, command, actor)

    async def _publish(
        self, change_id: str, command: PublishCommand | StartRolloutCommand, actor: Actor
    ) -> Publication:
        """发布先预检后锁 policy/change，CAS 基线与审核摘要并原子写版本和审计。"""
        actor.require(Permission.PUBLISH)
        rollout = command if isinstance(command, StartRolloutCommand) else None
        request_digest = digest(
            {"change_id": change_id}
            if rollout is None
            else {
                "change_id": change_id,
                "action": RolloutAction.START,
                **rollout.model_dump(exclude={"idempotency_key"}),
            }
        )
        existing = await self._existing_publication(command.idempotency_key, request_digest, actor)
        if existing:
            return existing
        candidate = await self.get(change_id, actor)
        policy_id, bundle_data = candidate.policy_id, candidate.bundle
        initial_policy = await self.get_policy_by_id(policy_id, actor)
        if initial_policy.deleted_at is not None:
            # 删除可能刚等到另一相同发布提交；优先重读已发生的成功回执。
            existing = await self._existing_publication(
                command.idempotency_key, request_digest, actor
            )
            if existing:
                return existing
            require_policy_available(initial_policy)
        await self._preflight_publication(bundle_data, policy_id, actor)
        policy = await self.get_policy_by_id(policy_id, actor, lock=True)
        existing = await self._existing_publication(command.idempotency_key, request_digest, actor)
        if existing:
            return existing
        require_policy_available(policy)
        PolicyTrafficService.require_idle(policy)
        change = await self.get(change_id, actor, lock=True)
        if rollout is not None:
            self.assert_revision(change, rollout.expected_revision)
            traffic = PolicyTrafficService(self.session)
            if policy.active_version is None:
                raise DomainError("ROLLOUT_BASE_REQUIRED", "首次发布须先建立稳定版本", 409)
            stable = await traffic.version(policy, policy.active_version)
            traffic.check_kafka_mappings(stable, bundle_data)
        await self._require_checked(change, actor)
        if change.status != ChangeStatus.APPROVED or change.content_digest != digest(bundle_data):
            raise InputRejectedError(
                "APPROVAL_REQUIRED",
                "当前候选尚未人工批准",
                409,
                correction="本次未发布。向用户说明仍需对当前候选完成真实人工审核；工具确认不能代替审核，不要重复发布或自动批准。",
            )
        review = await self.session.scalar(
            select(Review).where(
                Review.change_id == change.id,
                Review.revision == change.revision,
                Review.content_digest == change.content_digest,
                Review.base_version == change.base_version,
                Review.report_digest == digest(change.check_report),
                Review.decision == ReviewDecision.APPROVE,
            )
        )
        if review is None:
            raise InputRejectedError(
                "APPROVAL_REQUIRED",
                "缺少当前内容的可信批准",
                409,
                correction="本次未发布。需要当前修订、内容与检查结果对应的真实人工批准；不要伪造批准或重放发布。",
            )
        if policy.active_version != change.base_version:
            raise DomainError("BASE_VERSION_CONFLICT", "发布基线已变化，需要重新检查和审核", 409)
        maximum = await self.session.scalar(
            select(func.max(PolicyVersion.version)).where(PolicyVersion.policy_id == policy.id)
        )
        version = (maximum or 0) + 1
        publication = Publication(
            tenant_id=actor.tenant_id,
            policy_id=policy.id,
            change_id=change.id,
            version=version,
            previous_version=policy.active_version,
            idempotency_key=command.idempotency_key,
            request_digest=request_digest,
            content_digest=change.content_digest,
            rollout_action=RolloutAction.START if rollout else None,
            rollout_bps=rollout.basis_points if rollout else None,
        )
        await self._reserve_publication(publication, actor)
        self.session.add(
            PolicyVersion(
                tenant_id=actor.tenant_id,
                policy_id=policy.id,
                version=version,
                bundle=change.bundle,
                content_digest=change.content_digest,
                change_id=change.id,
            )
        )
        change.status = ChangeStatus.PUBLISHED
        if rollout:
            policy.rollout_publication_id = publication.id
        else:
            policy.active_version = version
        record_audit(
            self.session,
            actor,
            AuditEvent(
                action="policy.rollout.start" if rollout else "policy.publish",
                resource_id=policy.uid,
                payload={
                    "version": version,
                    "publication_id": publication.uid,
                    "digest": change.content_digest,
                    **(
                        {
                            "basis_points": rollout.basis_points,
                            "stable_version": policy.active_version,
                        }
                        if rollout
                        else {}
                    ),
                },
            ),
        )
        await self._commit()
        return publication

    async def update_rollout(
        self, policy_id: str, command: UpdateRolloutCommand, actor: Actor
    ) -> Publication:
        """锁定策略后以所见回执做 CAS；调量、终止或晋级与新回执和审计原子提交。"""
        actor.require(Permission.PUBLISH)
        request_digest = digest(
            {
                "policy_id": policy_id,
                "operation": "rollout",
                **command.model_dump(exclude={"idempotency_key"}),
            }
        )
        traffic = PolicyTrafficService(self.session)
        if command.action != RolloutAction.STOP:
            initial = await self.get_policy(policy_id, actor)
            existing = await self._existing_publication(
                command.idempotency_key, request_digest, actor
            )
            if existing:
                return existing
            observed = await traffic.require_revision(initial, command.expected_revision_id)
            if observed.rollout_bps is not None and command.target_share > observed.rollout_bps:
                target = await traffic.version(initial, observed.version)
                if (
                    target.content_digest != observed.content_digest
                    or digest(target.bundle) != target.content_digest
                ):
                    raise DomainError("VERSION_UNAVAILABLE", "灰度版本与发布快照不一致", 503)
                await self._preflight_publication(target.bundle, initial.id, actor)
        policy = await self.get_policy(policy_id, actor, lock=True)
        existing = await self._existing_publication(command.idempotency_key, request_digest, actor)
        if existing:
            return existing
        require_policy_available(policy)
        current = await traffic.require_revision(policy, command.expected_revision_id)
        share = command.target_share
        receipt = Publication(
            tenant_id=actor.tenant_id,
            policy_id=policy.id,
            change_id=current.change_id,
            version=current.version,
            previous_version=policy.active_version,
            content_digest=current.content_digest,
            idempotency_key=command.idempotency_key,
            request_digest=request_digest,
            rollout_action=command.action,
            rollout_bps=share,
        )
        await self._reserve_publication(receipt, actor)
        policy.rollout_publication_id = (
            receipt.id if command.action == RolloutAction.ADJUST else None
        )
        if command.action == RolloutAction.PROMOTE:
            policy.active_version = receipt.version
        record_audit(
            self.session,
            actor,
            AuditEvent(
                action=f"policy.rollout.{command.action.value}",
                resource_id=policy.uid,
                payload={
                    "version": receipt.version,
                    "stable_version": receipt.previous_version,
                    "previous_basis_points": current.rollout_bps,
                    "basis_points": share,
                    "publication_id": receipt.uid,
                    "reason": command.reason,
                },
            ),
        )
        await self._commit()
        return receipt

    async def rollback(self, policy_id: str, command: RollbackCommand, actor: Actor) -> Publication:
        """记录实际发布冲突尝试；失败不代表事务提交，幂等成功不增加冲突数。"""
        try:
            return await self._rollback(policy_id, command, actor)
        except DomainError as error:
            self._observe_conflict(PublicationAction.ROLLBACK, error)
            raise

    async def _rollback(
        self, policy_id: str, command: RollbackCommand, actor: Actor
    ) -> Publication:
        """回滚保留全部历史版本；只原子切换 active_version，并记录独立发布事实。"""
        actor.require(Permission.PUBLISH)
        request_digest = digest(
            {"policy_id": policy_id, **command.model_dump(exclude={"idempotency_key"})}
        )
        existing = await self._existing_publication(command.idempotency_key, request_digest, actor)
        if existing:
            return existing
        initial_policy = await self.get_policy(policy_id, actor)
        if initial_policy.deleted_at is not None:
            existing = await self._existing_publication(
                command.idempotency_key, request_digest, actor
            )
            if existing:
                return existing
            require_policy_available(initial_policy)
        target = await self.session.scalar(
            select(PolicyVersion).where(
                PolicyVersion.policy_id == initial_policy.id,
                PolicyVersion.tenant_id == actor.tenant_id,
                PolicyVersion.version == command.target_version,
            )
        )
        if target is None:
            raise InputRejectedError(
                "NOT_FOUND",
                "已审核版本不存在",
                404,
                correction="本次未回退。读取授权策略的历史版本目录并核对目标版本，不修改当前生效指针。",
            )
        bundle_data, target_digest = target.bundle, target.content_digest
        input_policy_id = initial_policy.id
        await self._preflight_publication(bundle_data, input_policy_id, actor)
        policy = await self.get_policy(policy_id, actor, lock=True)
        existing = await self._existing_publication(command.idempotency_key, request_digest, actor)
        if existing:
            return existing
        require_policy_available(policy)
        if policy.active_version != command.expected_version:
            raise DomainError("BASE_VERSION_CONFLICT", "当前版本已变化", 409)
        PolicyTrafficService.require_idle(policy)
        await PolicyTrafficService(self.session).require_full_release(policy, command.target_version)
        publication = Publication(
            tenant_id=actor.tenant_id,
            policy_id=policy.id,
            version=command.target_version,
            previous_version=policy.active_version,
            idempotency_key=command.idempotency_key,
            request_digest=request_digest,
            content_digest=target_digest,
        )
        await self._reserve_publication(publication, actor)
        policy.active_version = command.target_version
        record_audit(
            self.session,
            actor,
            AuditEvent(
                action="policy.rollback",
                resource_id=policy_id,
                payload={"target_version": command.target_version, "reason": command.reason},
            ),
        )
        await self._commit()
        return publication

    async def diff(self, change_id: str, actor: Actor) -> dict[str, object]:
        """比较不可变基线与当前候选，返回稳定文本差异。"""
        change = await self.get(change_id, actor)
        base = await self.session.scalar(
            select(PolicyVersion).where(
                PolicyVersion.policy_id == change.policy_id,
                PolicyVersion.version == change.base_version,
            )
        )
        import json

        before = json.dumps(
            base.bundle if base else {}, ensure_ascii=False, indent=2, sort_keys=True
        )
        after = json.dumps(change.bundle, ensure_ascii=False, indent=2, sort_keys=True)
        return {
            "base_version": change.base_version,
            "revision": change.revision,
            "diff": "\n".join(
                difflib.unified_diff(
                    before.splitlines(),
                    after.splitlines(),
                    fromfile="base",
                    tofile="candidate",
                    lineterm="",
                )
            ),
            "content_digest": digest(change.bundle),
        }

    async def project_change(self, row: Change) -> "ChangeResponse":
        """将单项候选的内部父键解析为公开资源身份；目录使用批量联表。"""
        from agent_platform.modules.changes.read_models import ChangeResponse

        policy_uid = await self.session.scalar(select(Policy.uid).where(Policy.id == row.policy_id))
        if policy_uid is None:
            raise DomainError("NOT_FOUND", "策略不存在", 404)
        return ChangeResponse(
            id=row.uid,
            policy_id=policy_uid,
            revision=row.revision,
            origin=row.origin,
            status=row.status,
            bundle=row.bundle,
            base_version=row.base_version,
            check_report=row.check_report,
            content_digest=row.content_digest,
        )

    async def project_publication(self, row: Publication) -> "PublicationResponse":
        """发布回执只包含公开身份；历史空候选保持为空。"""
        from agent_platform.modules.changes.read_models import PublicationResponse

        policy_uid = await self.session.scalar(select(Policy.uid).where(Policy.id == row.policy_id))
        change_uid = (
            await self.session.scalar(select(Change.uid).where(Change.id == row.change_id))
            if row.change_id is not None
            else None
        )
        if policy_uid is None:
            raise DomainError("NOT_FOUND", "策略不存在", 404)
        return PublicationResponse(
            id=row.uid,
            policy_id=policy_uid,
            change_id=change_uid,
            version=row.version,
            previous_version=row.previous_version,
            content_digest=row.content_digest,
        )
