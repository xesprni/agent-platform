"""从 MySQL 发布回执解析在线流量。策略行锁串行化选版、调量和晋级。"""

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.modules.changes.models import Publication
from agent_platform.modules.policies.kafka_input_contracts import KafkaInputs
from agent_platform.modules.policies.kafka_input_mapping import KafkaInputMapper
from agent_platform.modules.policies.models import Policy, PolicyVersion
from agent_platform.modules.policies.traffic import (
    RolloutAction,
    RolloutDecision,
    RolloutOverview,
    TrafficCounts,
    TrafficLimits,
    subject_bucket,
)
from agent_platform.modules.runs.models import Run, RunStatus
from agent_platform.shared.contracts import DomainError


@dataclass(frozen=True, kw_only=True)
class SelectedVersion:
    """只在受理事务内使用的版本与灰度证据，普通发布没有分流信息。"""

    version: PolicyVersion
    publication_id: int | None = None
    decision: RolloutDecision | None = None


class PolicyTrafficService:
    """调用方持有策略锁后选版，只读取本策略的权威配置，不访问外部系统。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def version(self, policy: Policy, number: int | None) -> PolicyVersion:
        """加载确切版本；缺少基线或完整快照时保留明确错误。"""
        if number is None:
            raise DomainError("POLICY_NOT_PUBLISHED", "场景没有已发布策略", 409)
        version = await self.session.scalar(
            select(PolicyVersion).where(
                PolicyVersion.tenant_id == policy.tenant_id,
                PolicyVersion.policy_id == policy.id,
                PolicyVersion.version == number,
            )
        )
        if version is None:
            raise DomainError("VERSION_UNAVAILABLE", "指定策略版本无法加载", 503)
        return version

    async def active(self, policy: Policy) -> Publication | None:
        """验证指针、基线及租户；遇到破损配置时中止本次受理。"""
        if policy.rollout_publication_id is None:
            return None
        receipt = await self.session.scalar(
            select(Publication).where(
                Publication.id == policy.rollout_publication_id,
                Publication.policy_id == policy.id,
                Publication.tenant_id == policy.tenant_id,
            )
        )
        if (
            receipt is None
            or receipt.previous_version is None
            or receipt.previous_version != policy.active_version
            or receipt.rollout_bps is None
            or not 0 < receipt.rollout_bps < TrafficLimits.TOTAL_BPS
            or receipt.previous_version == receipt.version
            or receipt.rollout_action not in (RolloutAction.START, RolloutAction.ADJUST)
        ):
            raise DomainError("ROLLOUT_UNAVAILABLE", "无法读取当前灰度配置", 503)
        return receipt

    async def require_revision(self, policy: Policy, revision_id: str) -> Publication:
        """确认策略仍指向操作者所见回执，防止用旧比例确认放量或结束操作。"""
        receipt = await self.active(policy)
        if receipt is None or receipt.uid != revision_id:
            raise DomainError("REVISION_CONFLICT", "灰度配置已变化，请刷新后确认", 409)
        return receipt

    async def select_online(
        self, policy: Policy, subject_id: str, *, stable: PolicyVersion | None = None
    ) -> SelectedVersion:
        """在同一短事务固定版本；Kafka 可复用读取公共输入映射时取得的稳定快照。"""
        receipt = await self.active(policy)
        if receipt is None:
            return SelectedVersion(
                version=stable or await self.version(policy, policy.active_version)
            )
        assert receipt.previous_version is not None and receipt.rollout_bps is not None
        decision = RolloutDecision(
            revision_id=receipt.uid,
            stable_version=receipt.previous_version,
            candidate_version=receipt.version,
            basis_points=receipt.rollout_bps,
            bucket=subject_bucket(policy.tenant_id, policy.uid, receipt.version, subject_id),
        )
        version = (
            stable
            if stable and stable.version == decision.selected_version
            else (await self.version(policy, decision.selected_version))
        )
        return SelectedVersion(version=version, publication_id=receipt.id, decision=decision)

    async def require_full_release(self, policy: Policy, number: int) -> None:
        """历史固定计划和回滚只能选择曾全量生效的版本，保留灰度版本的审计和回放。"""
        if number == policy.active_version:
            return
        # 同一版本可能先 PROMOTE，之后又记录 STOP/ADJUST 等灰度操作。
        # 读取最新动作会把曾经全量生效的版本误判为灰度版本，因此只认
        # 普通发布（动作为空）或任意一次 PROMOTE 事实。
        released = await self.session.scalar(
            select(Publication.id)
            .where(
                Publication.tenant_id == policy.tenant_id,
                Publication.policy_id == policy.id,
                Publication.version == number,
                (Publication.rollout_action.is_(None))
                | (Publication.rollout_action == RolloutAction.PROMOTE),
            )
            .limit(1)
        )
        if released is None:
            raise DomainError("ROLLOUT_VERSION_NOT_PROMOTED", "目标灰度版本尚未全量发布", 409)

    async def overview(self, policy: Policy) -> RolloutOverview | None:
        """仅在打开灰度详情时按版本和终态聚合，不读取大字段或逐个遍历运行。"""
        receipts = (Publication.tenant_id == policy.tenant_id, Publication.policy_id == policy.id)
        latest = await self.session.scalar(
            select(Publication)
            .where(*receipts, Publication.rollout_action.is_not(None))
            .order_by(Publication.id.desc())
            .limit(1)
        )
        if latest is None:
            return None
        if (
            latest.previous_version is None
            or latest.rollout_bps is None
            or latest.rollout_action is None
        ):
            raise DomainError("ROLLOUT_UNAVAILABLE", "灰度记录不完整", 503)
        rows = await self.session.execute(
            select(Run.policy_version, Run.status, func.count())
            .join(Publication, Run.rollout_publication_id == Publication.id)
            .where(
                *receipts,
                Publication.version == latest.version,
                Run.tenant_id == policy.tenant_id,
                Run.policy_id == policy.id,
            )
            .group_by(Run.policy_version, Run.status)
        )
        stable, candidate = TrafficCounts(), TrafficCounts()
        for version, status, count in rows:
            group = candidate if version == latest.version else stable
            group.accepted += count
            if status == RunStatus.FAILED:
                group.failed += count
            elif status == RunStatus.TIMED_OUT:
                group.timed_out += count
        return RolloutOverview(
            revision_id=latest.uid,
            action=RolloutAction(latest.rollout_action),
            stable_version=latest.previous_version,
            candidate_version=latest.version,
            basis_points=latest.rollout_bps,
            stable=stable,
            candidate=candidate,
        )

    @staticmethod
    def require_idle(policy: Policy) -> None:
        """普通发布、回滚和删除在活动灰度期间须先显式结束本轮。"""
        if policy.rollout_publication_id is not None:
            raise DomainError("ROLLOUT_ACTIVE", "本策略正在灰度，请先全量发布或停止灰度", 409)

    @staticmethod
    def check_kafka_mappings(stable: PolicyVersion, candidate: dict[str, object]) -> None:
        """每个来源的幂等键与分桶键须同源；业务数据映射由实际执行版本决定。"""
        baseline = KafkaInputs.by_trigger(stable.bundle.get("kafka_inputs"))
        proposed = KafkaInputs.by_trigger(candidate.get("kafka_inputs"))
        for trigger_id in baseline.keys() | proposed.keys():
            if KafkaInputMapper.identity_paths(
                baseline.get(trigger_id)
            ) != KafkaInputMapper.identity_paths(proposed.get(trigger_id)):
                raise DomainError(
                    "ROLLOUT_KAFKA_MAPPING_CONFLICT",
                    "灰度两版的 Kafka 请求 ID 和主体 ID 须取自相同路径",
                    409,
                )
