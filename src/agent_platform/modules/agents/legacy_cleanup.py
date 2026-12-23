"""本机旧开发Agent的精确清单与清理；不对外暴露全库删除能力。

先停写、完整物理备份并隔离恢复，再调用apply。SDK和ORM不是同一事务：
先持久冻结与审计，再删除精确SDK状态，最后一个有界Profile关系图原子提交。
未知来源、混合最新版、业务引用或未知效果均保守排除，不改变源数据库数据。
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal, Protocol

from pydantic import Field
from sqlalchemy import ColumnElement, case, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.adapters.agent_runtime.persistence import PurgeAgentStateCommand
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.models import (
    AgentEvent,
    AgentMessage,
    AgentProfile,
    AgentProfileRevision,
    AgentRun,
    AgentThread,
    AgentThreadPurgeTarget,
    AgentToolReceipt,
)
from agent_platform.modules.agents.profile_access import AgentProfileAccess
from agent_platform.modules.agents.usage_models import AgentModelRequestUsage
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.changes.models import Change
from agent_platform.modules.connections.execution_models import DatabaseExecutionReceipt
from agent_platform.modules.history.models import HistoryAnalysisReport
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.schemas import StrictModel
from agent_platform.modules.runs.models import TERMINAL_STATUSES, Run, RunAttempt, RunSnapshot
from agent_platform.modules.schedules.models import Schedule, ScheduleTrigger
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest


class LegacyCleanupLimits:
    """本机一次性维护预算；较大的历史对象需另行核验，不能无界扫描。"""

    MAX_PROFILES: Final = 20
    MAX_ROWS: Final = 1000
    SDK_BATCH: Final = 50
    SDK_TIMEOUT_SECONDS: Final = 15
    FROZEN_STATE: Final = "LEGACY_CLEANUP"
    LATEST_SCHEMA_VERSION: Final = 4
    INVALID_VERSION: Final = -1
    LEGACY_SCHEMA_VERSIONS: Final = frozenset({1, 2, 3})
    KNOWN_PROMPT_VERSIONS: Final = frozenset({1, 2})
    REPORT_REFERENCE_PATHS: Final = (
        "$.evidence[*].source_run_id", "$.evidence[*].replay_run_id",
    )
    CHECK_REFERENCE_PATHS: Final = (
        "$.evidence.fixed_sample_runs.*", "$.evidence.replay_run_ids",
        "$.checks[*].samples[*].run_id", "$.checks[*].samples[*].source_run_id",
    )


class LegacyCleanupScope(StrictModel):
    """目标来自用户审阅的本机开发对象清单；身份不由该对象授予。"""

    profile_ids: list[str] = Field(min_length=1, max_length=LegacyCleanupLimits.MAX_PROFILES)
    reason: str = Field(min_length=5, max_length=2000)


class LegacyCleanupTarget(StrictModel):
    """封存指纹和精确SDK定位；不存配置/消息正文或凭据。"""

    profile_id: str
    fingerprint: str
    revision: int
    thread_ids: list[str]
    run_ids: list[str]
    checkpoints: dict[str, list[str]]
    counts: dict[str, int]


class LegacyCleanupManifest(StrictModel):
    """带身份和源环境指纹的维护清单，不接受全库或namespace通配。"""

    cleanup_id: str
    tenant_id: str
    actor_id: str
    source_fingerprint: str
    reason: str
    targets: list[LegacyCleanupTarget]
    excluded: dict[str, str]


class LegacyCleanupEvidence(StrictModel):
    """CLI在验证实际备份摘要和恢复记录后提供，服务不伪称验证了物理恢复。"""

    backup_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    restore_verified: Literal[True]
    maintenance_confirmed: Literal[True]


class LegacyCleanupResult(StrictModel):
    """完成仅表示精确清单内目标已提交删除，排除对象未修改。"""

    cleanup_id: str
    completed: list[str]
    excluded: dict[str, str]
    preserves_shared_resources_and_audit: Literal[True] = True


@dataclass(frozen=True, kw_only=True)
class CleanupGraph:
    """一份有界关系图；run固定正文只投影必要标记，不加载大bundle。"""

    target: LegacyCleanupTarget
    threads: Sequence[AgentThread]


class LegacyCleanupPersistence(Protocol):
    """维护只需要SDK精确删除能力，不创建图或调用模型。"""

    async def purge_thread_state(self, command: PurgeAgentStateCommand) -> None: ...


class LegacyAgentCleanupService:
    """只处理调用者可见且自有会话的纯旧开发对象；SDK注入便于隔离验证。"""

    def __init__(self, database: Database, source_fingerprint: str,
                 persistence: LegacyCleanupPersistence | None = None) -> None:
        self.database = database
        self.source_fingerprint = source_fingerprint
        self.persistence = persistence

    @staticmethod
    async def _operator(session: AsyncSession, actor: Actor) -> None:
        for permission in (Permission.READ, Permission.EDIT, Permission.EXECUTE, Permission.IDENTITY_MANAGE):
            actor.require(permission)
        row = await session.scalar(select(Identity).where(Identity.id == actor.internal_id,
            Identity.tenant_id == actor.tenant_id, Identity.enabled.is_(True), Identity.kind == "human"))
        if row is None:
            raise DomainError("CLEANUP_OPERATOR_REQUIRED", "清理需要有效人工维护身份及当前权限", 403)
        current = await AuthorizationReader(session).actor(row)
        if not actor.permissions.issubset(current.permissions):
            raise DomainError("CLEANUP_OPERATOR_REQUIRED", "清理需要有效人工维护身份及当前权限", 403)

    async def plan(self, scope: LegacyCleanupScope, actor: Actor) -> LegacyCleanupManifest:
        """只读生成候选/排除清单；不可见目标统一排除，不泄露其正文。"""
        targets: list[LegacyCleanupTarget] = []
        excluded: dict[str, str] = {}
        async with self.database.sessions() as session:
            await self._operator(session, actor)
            for profile_id in sorted(set(scope.profile_ids)):
                try:
                    graph = await self._graph(session, profile_id, actor)
                    targets.append(graph.target)
                except DomainError as error:
                    excluded[profile_id] = error.code
        return LegacyCleanupManifest(cleanup_id=new_id(), tenant_id=actor.tenant_id,
            actor_id=actor.id, source_fingerprint=self.source_fingerprint,
            reason=scope.reason, targets=targets, excluded=excluded)

    @staticmethod
    def _protocol_marker(field: ColumnElement[object]) -> ColumnElement[int]:
        """严格保留 JSON 类型。字符串和布尔不得转成旧版号，缺省与非法标记必须区分。"""
        kind = func.coalesce(func.json_type(field), "NULL")
        invalid = LegacyCleanupLimits.INVALID_VERSION
        return case(
            (kind == "NULL", None),
            (kind == "INTEGER", func.coalesce(field.as_integer(), invalid)),
            else_=invalid,
        )

    @staticmethod
    def _legacy_version(declared: object, prompt: object) -> int:
        """仅识别曾受支持的旧标记；不把布尔值/字符串或未来协议猜为旧数据。"""
        if type(declared) is int and declared == LegacyCleanupLimits.LATEST_SCHEMA_VERSION:
            raise DomainError("CLEANUP_LATEST_OR_MIXED", "包含最新版固定配置", 409)
        version = 1 if declared is None else declared
        if (type(version) is not int or version not in LegacyCleanupLimits.LEGACY_SCHEMA_VERSIONS
                or (prompt is None and version == 3)
                or (prompt is not None and (type(prompt) is not int
                    or prompt not in LegacyCleanupLimits.KNOWN_PROMPT_VERSIONS))):
            raise DomainError("CLEANUP_PROTOCOL_UNKNOWN", "存在未知协议标记，禁止猜测清理", 409)
        return version

    @staticmethod
    async def _assert_owned_freeze(session: AsyncSession, graph: CleanupGraph,
                                   manifest: LegacyCleanupManifest) -> None:
        """只允许同一封存批次重试其冻结状态，不接管其他维护或普通purge。"""
        if not any(thread.purge_state == LegacyCleanupLimits.FROZEN_STATE for thread in graph.threads):
            return
        audit = await session.scalar(select(AuditRecord.id).where(
            AuditRecord.tenant_id == manifest.tenant_id,
            AuditRecord.resource_id == graph.target.profile_id,
            AuditRecord.action == "agent.legacy_cleanup.frozen",
            AuditRecord.payload["cleanup_id"].as_string() == manifest.cleanup_id,
            AuditRecord.payload["manifest_fingerprint"].as_string() == graph.target.fingerprint,
        ).limit(1))
        if audit is None:
            raise DomainError("CLEANUP_FREEZE_CONFLICT", "目标已被其他清理批次冻结", 409)

    async def _graph(self, session: AsyncSession, profile_id: str, actor: Actor,
                     *, lock: bool = False) -> CleanupGraph:
        profile = await AgentProfileAccess.require(session, profile_id, actor, lock=lock)
        revisions = (await session.execute(select(AgentProfileRevision.id,
            AgentProfileRevision.revision, AgentProfileRevision.digest,
            AgentProfileRevision.schema_version,
            self._protocol_marker(AgentProfileRevision.config["schema_version"]).label("declared"),
            self._protocol_marker(AgentProfileRevision.config["prompt"]["protocol_version"]).label("prompt"))
            .where(AgentProfileRevision.profile_id == profile.id)
            .order_by(AgentProfileRevision.revision).limit(LegacyCleanupLimits.MAX_ROWS + 1))).all()
        if not revisions or len(revisions) > LegacyCleanupLimits.MAX_ROWS:
            raise DomainError("CLEANUP_GRAPH_LIMIT", "修订缺失或超过维护批次上限", 409)
        if any(row.schema_version == LegacyCleanupLimits.LATEST_SCHEMA_VERSION for row in revisions):
            # 连不完整的v4开发草稿也保留，不能拿prompt缺标记当作删除最新版的理由。
            raise DomainError("CLEANUP_LATEST_OR_MIXED", "包含最新版修订，禁止按旧开发对象清理", 409)
        for row in revisions:
            if self._legacy_version(row.declared, row.prompt) != row.schema_version:
                raise DomainError("CLEANUP_PROTOCOL_UNKNOWN", "列版本与正文协议不一致", 409)
        known_revisions = {row.revision for row in revisions}
        revision_versions = {row.revision: row.schema_version for row in revisions}
        if profile.revision not in known_revisions or (profile.active_revision is not None and profile.active_revision not in known_revisions):
            raise DomainError("CLEANUP_ORPHAN_GRAPH", "草稿或发布指针缺少对应修订", 409)
        query = select(AgentThread).where(AgentThread.profile_id == profile.id).order_by(AgentThread.id)
        threads = (await session.scalars((query.with_for_update() if lock else query)
            .limit(LegacyCleanupLimits.MAX_ROWS + 1))).all()
        if len(threads) > LegacyCleanupLimits.MAX_ROWS:
            raise DomainError("CLEANUP_GRAPH_LIMIT", "会话超过维护批次上限", 409)
        if any(t.tenant_id != actor.tenant_id or t.actor_id != actor.internal_id for t in threads):
            raise DomainError("CLEANUP_OTHER_OWNER", "存在不属于维护身份的私人会话", 409)
        if any(t.active_run_id is not None for t in threads):
            raise DomainError("CLEANUP_WRITER_ACTIVE", "会话尚被运行占用，必须先正常收尾", 409)
        if any(t.profile_revision is not None and t.profile_revision not in known_revisions for t in threads):
            raise DomainError("CLEANUP_ORPHAN_GRAPH", "会话固定修订不存在", 409)
        allowed_purge_states = {"ACTIVE", LegacyCleanupLimits.FROZEN_STATE} if lock else {"ACTIVE"}
        if any(t.purge_state not in allowed_purge_states or t.purge_claim_token is not None for t in threads):
            raise DomainError("CLEANUP_PURGE_IN_PROGRESS", "会话已进入其他清理流程，请先完成原批次", 409)
        thread_ids = [t.id for t in threads]
        runs = (await session.execute(select(Run.id, Run.uid, Run.kind, Run.status, Run.tenant_id, Run.actor_id,
            AgentRun.thread_id, AgentRun.profile_revision, AgentRun.writer_stopped,
            AgentRun.checkpoint_id, Run.bundle["profile_id"].as_string().label("profile_id"),
            func.json_type(Run.bundle["config"]).label("config_type"),
            self._protocol_marker(Run.bundle["config"]["schema_version"]).label("schema"),
            self._protocol_marker(Run.bundle["config"]["prompt"]["protocol_version"]).label("prompt"),
            Run.bundle["config"]["memory"]["enabled"].as_boolean().label("memory_enabled"))
            .join(AgentRun, AgentRun.run_id == Run.id).where(AgentRun.thread_id.in_(thread_ids))
            .order_by(Run.id).limit(LegacyCleanupLimits.MAX_ROWS + 1))).all()
        if len(runs) > LegacyCleanupLimits.MAX_ROWS:
            raise DomainError("CLEANUP_GRAPH_LIMIT", "运行超过维护批次上限", 409)
        if any(r.tenant_id != actor.tenant_id or r.actor_id != actor.internal_id or r.kind != "AGENT" for r in runs):
            raise DomainError("CLEANUP_LATEST_OR_MIXED", "存在跨租户或最新版运行", 409)
        threads_by_id = {thread.id: thread for thread in threads}
        for run in runs:
            if (run.config_type != "OBJECT" or run.profile_id != profile_id
                    or run.profile_revision not in known_revisions):
                raise DomainError("CLEANUP_ORPHAN_GRAPH", "运行固定Profile、配置或修订不完整", 409)
            if self._legacy_version(run.schema, run.prompt) != revision_versions[run.profile_revision]:
                raise DomainError("CLEANUP_PROTOCOL_UNKNOWN", "运行固定协议与修订不一致", 409)
            if run.checkpoint_id is None and threads_by_id[run.thread_id].checkpoint_generation != 0:
                raise DomainError("CLEANUP_SDK_TARGET_UNKNOWN", "非初代会话缺少精确checkpoint定位", 409)
        if any(r.status not in TERMINAL_STATUSES or not r.writer_stopped for r in runs):
            raise DomainError("CLEANUP_WRITER_UNPROVEN", "存在未结束或未证明停止的写入者", 409)
        run_ids = [r.id for r in runs]
        if await session.scalar(select(AgentRun.run_id).where(AgentRun.thread_id.in_(thread_ids),
                AgentRun.run_id.not_in(run_ids)).limit(1)) is not None:
            raise DomainError("CLEANUP_ORPHAN_GRAPH", "运行关系不完整，禁止猜测清理", 409)
        if await session.scalar(select(Run.id).where(Run.tenant_id == actor.tenant_id,
                Run.bundle["profile_id"].as_string() == profile_id, Run.id.not_in(run_ids)).limit(1)) is not None:
            raise DomainError("CLEANUP_EXTERNAL_REFERENCE", "存在清单外运行引用", 409)
        # 以下业务证据可能是规则、报告或远端副作用的来源，保守排除而不是级联抹除。
        references = [
            select(Schedule.id).where(Schedule.tenant_id == actor.tenant_id,
                Schedule.definition["parameters"]["profile_id"].as_string() == profile_id),
            select(ScheduleTrigger.id).where(ScheduleTrigger.run_id.in_(run_ids)),
            select(HistoryAnalysisReport.id).where(HistoryAnalysisReport.parent_run_id.in_(run_ids)),
            select(AgentToolReceipt.id).where(AgentToolReceipt.run_id.in_(run_ids)),
            select(DatabaseExecutionReceipt.id).where(DatabaseExecutionReceipt.run_id.in_(run_ids)),
            select(AgentModelRequestUsage.run_id).where(AgentModelRequestUsage.run_id.in_(run_ids),
                AgentModelRequestUsage.settled.is_(False)),
            select(Run.id).where(Run.tenant_id == actor.tenant_id, Run.id.not_in(run_ids),
                Run.inputs["source_run_id"].as_string().in_([r.uid for r in runs])),
        ]
        for reference_query in references:
            if await session.scalar(reference_query.limit(1)) is not None:
                raise DomainError("CLEANUP_BUSINESS_REFERENCE", "存在计划、报告、回执或清单外证据引用，已排除", 409)
        if run_ids:
            # 只检查既有结构中定义的引用路径，不读取大正文或搜索任意JSON字符串。
            identifiers = json.dumps([r.uid for r in runs])
            report_reference = or_(*(func.json_overlaps(
                func.json_extract(HistoryAnalysisReport.statistics, path), identifiers) == 1
                for path in LegacyCleanupLimits.REPORT_REFERENCE_PATHS))
            check_reference = or_(*(func.json_overlaps(
                func.json_extract(Change.check_report, path), identifiers) == 1
                for path in LegacyCleanupLimits.CHECK_REFERENCE_PATHS))
            for evidence_query in (
                select(HistoryAnalysisReport.id).where(HistoryAnalysisReport.tenant_id == actor.tenant_id,
                    report_reference),
                select(Change.id).where(Change.tenant_id == actor.tenant_id, check_reference),
            ):
                if await session.scalar(evidence_query.limit(1)) is not None:
                    raise DomainError("CLEANUP_BUSINESS_REFERENCE", "报告或策略检查仍引用目标运行", 409)
        counts = {"agent_profile": 1, "agent_profile_revision": len(revisions),
                  "agent_thread": len(threads), "agent_run": len(runs), "run": len(runs)}
        for model, condition in (
            (AgentMessage, AgentMessage.thread_id.in_(thread_ids)),
            (AgentEvent, AgentEvent.run_id.in_(run_ids)),
            (AgentThreadPurgeTarget, AgentThreadPurgeTarget.thread_id.in_(thread_ids)),
            (AgentModelRequestUsage, AgentModelRequestUsage.run_id.in_(run_ids)),
            (RunAttempt, RunAttempt.run_id.in_(run_ids)),
            (RunSnapshot, RunSnapshot.run_id.in_(run_ids)),
        ):
            count = await session.scalar(select(func.count()).select_from(model).where(condition)) or 0
            if count > LegacyCleanupLimits.MAX_ROWS:
                raise DomainError("CLEANUP_GRAPH_LIMIT", "子记录超过维护批次上限", 409)
            if model is AgentThreadPurgeTarget and count:
                raise DomainError("CLEANUP_PURGE_IN_PROGRESS", "已有SDK清理目标，不能丢弃原定位清单", 409)
            counts[model.__tablename__] = count
        checkpoints: dict[str, list[str]] = {t.uid: [] for t in threads}
        for run in runs:
            checkpoint = run.checkpoint_id or digest({"tenant": actor.tenant_id, "actor": actor.id,
                "thread": threads_by_id[run.thread_id].uid if run.memory_enabled is not False else run.uid})
            checkpoints[threads_by_id[run.thread_id].uid].append(checkpoint)
        checkpoints = {key: sorted(set(value)) for key, value in checkpoints.items()}
        checkpoint_ids = [key for keys in checkpoints.values() for key in keys]
        if checkpoint_ids and await session.scalar(select(AgentRun.run_id).where(
                AgentRun.checkpoint_id.in_(checkpoint_ids), AgentRun.run_id.not_in(run_ids)).limit(1)) is not None:
            raise DomainError("CLEANUP_EXTERNAL_REFERENCE", "checkpoint仍由清单外运行引用", 409)
        fingerprint = digest({"profile": {"id": profile.id, "owner": profile.owner_id,
            "revision": profile.revision, "active_revision": profile.active_revision},
            "revisions": [list(row) for row in revisions],
            "threads": [{"id": t.id, "revision": t.profile_revision,
                "generation": t.checkpoint_generation} for t in threads],
            "runs": [list(row) for row in runs], "counts": counts, "checkpoints": checkpoints})
        return CleanupGraph(target=LegacyCleanupTarget(profile_id=profile_id,
            fingerprint=fingerprint, revision=profile.revision, thread_ids=[t.uid for t in threads],
            run_ids=[r.uid for r in runs], checkpoints=checkpoints, counts=counts), threads=threads)

    async def apply(self, manifest: LegacyCleanupManifest, evidence: LegacyCleanupEvidence,
                    actor: Actor) -> LegacyCleanupResult:
        """调用者须已冻结本机写服务；指纹变化失败，SDK部分成功后原冻结事实供重试。"""
        if (manifest.tenant_id != actor.tenant_id or manifest.actor_id != actor.id
                or manifest.source_fingerprint != self.source_fingerprint):
            raise DomainError("CLEANUP_MANIFEST_MISMATCH", "清单身份或数据库环境不匹配", 409)
        if any(target.run_ids for target in manifest.targets) and self.persistence is None:
            raise DomainError("CLEANUP_SDK_REQUIRED", "含运行对象需已打开的SDK清理适配器", 409)
        completed: list[str] = []
        for target in manifest.targets:
            async with self.database.sessions.begin() as session:
                await self._operator(session, actor)
                existing = await session.scalar(select(AgentProfile).where(AgentProfile.uid == parse_public_uid(target.profile_id), AgentProfile.tenant_id == actor.tenant_id))
                if existing is None:
                    audit = await session.scalar(select(AuditRecord.id).where(
                        AuditRecord.tenant_id == actor.tenant_id,
                        AuditRecord.action == "agent.legacy_cleanup.completed",
                        AuditRecord.resource_id == target.profile_id,
                        AuditRecord.payload["cleanup_id"].as_string() == manifest.cleanup_id).limit(1))
                    if audit is None:
                        raise DomainError("CLEANUP_MANIFEST_CHANGED", "目标消失且缺少本清单完成事实", 409)
                    completed.append(target.profile_id)
                    continue
                graph = await self._graph(session, target.profile_id, actor, lock=True)
                await self._assert_owned_freeze(session, graph, manifest)
                if graph.target != target:
                    raise DomainError("CLEANUP_MANIFEST_CHANGED", "关系或修订已变化，请重新封存清单", 409)
                existing.enabled = False
                for thread in graph.threads:
                    # 使用专用冻结态，普通后台会话purge不会抢走本机维护的SDK目标。
                    thread.purge_state = LegacyCleanupLimits.FROZEN_STATE
                record_audit(session, actor, AuditEvent(action="agent.legacy_cleanup.frozen",
                    resource_id=target.profile_id, payload={"cleanup_id": manifest.cleanup_id,
                        "manifest_fingerprint": target.fingerprint, "backup_sha256": evidence.backup_sha256,
                        "reason": manifest.reason}))
            if self.persistence is not None:
                for thread_id in target.thread_ids:
                    async with self.database.sessions() as session:
                        memory_keys = list(await session.scalars(select(Run.uid).join(AgentRun, AgentRun.run_id == Run.id).join(AgentThread, AgentThread.id == AgentRun.thread_id)
                            .where(AgentThread.uid == parse_public_uid(thread_id), AgentThread.tenant_id == actor.tenant_id).order_by(AgentRun.run_id)))
                    # 每类50个使合计不超过SDK公共适配器100目标预算。
                    checkpoints = target.checkpoints[thread_id]
                    for offset in range(0, max(len(checkpoints), len(memory_keys)), LegacyCleanupLimits.SDK_BATCH):
                        async with asyncio.timeout(LegacyCleanupLimits.SDK_TIMEOUT_SECONDS):
                            await self.persistence.purge_thread_state(PurgeAgentStateCommand(
                                checkpoint_ids=tuple(checkpoints[offset:offset + LegacyCleanupLimits.SDK_BATCH]),
                                memory_namespace=("agent_memory", actor.tenant_id, target.profile_id, actor.id),
                                memory_keys=tuple(memory_keys[offset:offset + LegacyCleanupLimits.SDK_BATCH])))
            async with self.database.sessions.begin() as session:
                await self._operator(session, actor)
                graph = await self._graph(session, target.profile_id, actor, lock=True)
                await self._assert_owned_freeze(session, graph, manifest)
                if graph.target != target:
                    raise DomainError("CLEANUP_MANIFEST_CHANGED", "SDK清理后关系变化，保留冻结状态供核查", 409)
                thread_ids = [thread.id for thread in graph.threads]
                run_ids = list(await session.scalars(select(Run.id).where(Run.uid.in_([parse_public_uid(uid) for uid in target.run_ids]), Run.tenant_id == actor.tenant_id)))
                profile_id = await session.scalar(select(AgentProfile.id).where(AgentProfile.uid == parse_public_uid(target.profile_id), AgentProfile.tenant_id == actor.tenant_id))
                for model, condition in (
                    (AgentMessage, AgentMessage.thread_id.in_(thread_ids)),
                    (AgentEvent, AgentEvent.run_id.in_(run_ids)),
                    (AgentThreadPurgeTarget, AgentThreadPurgeTarget.thread_id.in_(thread_ids)),
                    (AgentModelRequestUsage, AgentModelRequestUsage.run_id.in_(run_ids)),
                    (RunSnapshot, RunSnapshot.run_id.in_(run_ids)),
                    (RunAttempt, RunAttempt.run_id.in_(run_ids)),
                    (AgentRun, AgentRun.run_id.in_(run_ids)),
                    (Run, Run.id.in_(run_ids)),
                    (AgentThread, AgentThread.id.in_(thread_ids)),
                    (AgentProfileRevision, AgentProfileRevision.profile_id == profile_id),
                    (AgentProfile, AgentProfile.id == profile_id),
                ):
                    await session.execute(delete(model).where(condition))
                record_audit(session, actor, AuditEvent(action="agent.legacy_cleanup.completed",
                    resource_id=target.profile_id, payload={"cleanup_id": manifest.cleanup_id,
                        "fingerprint": target.fingerprint, "counts": target.counts,
                        "backup_sha256": evidence.backup_sha256, "reason": manifest.reason}))
            completed.append(target.profile_id)
        return LegacyCleanupResult(cleanup_id=manifest.cleanup_id, completed=completed,
                                   excluded=manifest.excluded)
