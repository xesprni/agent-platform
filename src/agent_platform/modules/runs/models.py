"""权威运行、固定取数与结果；Redis 只负责唤醒，不承载执行事实。"""

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import JSON, Index, Integer, String, UniqueConstraint, text
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column, validates

from agent_platform.bootstrap.database import Base, new_id, utcnow
from agent_platform.bootstrap.identifiers import PublicUUID, internal_id_type
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.modules.runs.business_identity import BusinessIdLimits


class RunStatus(StrEnum):
    """唯一有效状态在持有数据库行锁的用例中转换。"""

    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    RETRY_WAIT = "RETRY_WAIT"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    TIMED_OUT = "TIMED_OUT"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    RECOVERY_PENDING = "RECOVERY_PENDING"


TERMINAL_STATUSES = frozenset(
    {RunStatus.SUCCEEDED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.TIMED_OUT}
)


class Run(Base):
    """一个幂等接受事实；attempt token 保护所有运行证据和终态写入。"""

    __tablename__ = "run"
    __table_args__ = (
        UniqueConstraint("tenant_id", "client_id", "kind", "scenario", "request_id"),
        Index("ix_run_status_lease", "status", "lease_until", "kind", "id"),
        Index("ix_run_kind_status_deadline", "kind", "status", "deadline"),
        Index("ix_run_dispatch", "kind", "status", "next_attempt_at", "last_dispatch_at"),
        Index("ix_run_tenant_created", "tenant_id", "created_at", "id"),
        Index("ix_run_policy_created", "tenant_id", "policy_id", "created_at", "id"),
        Index("ix_run_kind_status_created", "tenant_id", "kind", "status", "created_at", "id"),
        Index("ix_run_agent_profile", "tenant_id", "agent_profile_ref", "actor_id"),
        Index(
            "ix_run_business_lookup",
            "tenant_id",
            "business_id",
            "kind",
            "scenario",
            "created_at",
            "id",
        ),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "统一权威运行",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    uid: Mapped[str] = mapped_column(
        PublicUUID(),
        unique=True,
        nullable=False,
        default=new_id,
        comment="稳定公开资源UUID；不作为内部关联键",
    )
    tenant_id: Mapped[str] = mapped_column(String(64), comment="可信租户命名空间")
    client_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "identity.id"},
        comment="接受请求的身份内部键",
    )
    actor_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "identity.id"},
        comment="操作者内部键",
    )
    kind: Mapped[str] = mapped_column(String(20), default="RULE", comment="资源或执行类型")
    mode: Mapped[str] = mapped_column(String(24), default="ONLINE", comment="执行模式")
    scenario: Mapped[str] = mapped_column(String(120), comment="业务场景标识")
    request_id: Mapped[str] = mapped_column(String(120), comment="请求幂等标识；不等同业务编号")
    business_id: Mapped[str | None] = mapped_column(
        String(BusinessIdLimits.MAX_LENGTH, collation="utf8mb4_bin"),
        nullable=True,
        comment="执行业务编号；区分大小写并保留前导零",
    )
    request_trace_id: Mapped[str | None] = mapped_column(String(36), comment="请求追踪标识")
    source_kind: Mapped[str] = mapped_column(
        String(20), default="UNKNOWN", server_default="UNKNOWN", comment="来源类型"
    )
    source_message_id: Mapped[int | None] = mapped_column(
        internal_id_type(), comment="来源消息内部键；由应用维护"
    )
    source_run_id: Mapped[int | None] = mapped_column(internal_id_type(), comment="来源运行内部键")
    input_digest: Mapped[str] = mapped_column(String(64), comment="输入内容摘要")
    policy_id: Mapped[int | None] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "policy.id"},
        comment="策略内部键",
    )
    policy_version: Mapped[int | None] = mapped_column(Integer, comment="固定策略版本号")
    rollout_publication_id: Mapped[int | None] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "publication.id"},
        comment="首次分流使用的回执键",
    )
    rollout_decision: Mapped[JsonObject | None] = mapped_column(
        JSON(none_as_null=True), comment="受理时固定的分桶与版本证据"
    )
    candidate_change_id: Mapped[int | None] = mapped_column(
        internal_id_type(), comment="候选内部键；由应用维护"
    )
    candidate_revision: Mapped[int | None] = mapped_column(Integer, comment="候选固定修订号")
    bundle_digest: Mapped[str] = mapped_column(String(64), comment="策略包内容摘要")
    delivery_snapshot: Mapped[JsonObject | None] = mapped_column(
        JSON,
        nullable=True,
        server_default=text("NULL"),
        comment="接受时冻结的独立投递目标；不改写流程包摘要",
    )
    agent_profile_ref: Mapped[str | None] = mapped_column(
        String(33).evaluates_none(), server_default="!", comment="固定快照的去连字符Profile标识；空值仅表示旧无绑定运行"
    )

    @validates("bundle")
    def _project_profile(self, key: str, bundle: dict[str, Any]) -> dict[str, Any]:
        """保留绑定与无绑定的区别；损坏标识不得进入旧记录所有者兼容分支。"""
        profile = bundle.get("profile_id")
        if profile is None:
            self.agent_profile_ref = None
        else:
            normalized = profile.replace("-", "") if isinstance(profile, str) else ""
            self.agent_profile_ref = normalized if len(normalized) == 32 else "!"
        return bundle

    bundle: Mapped[dict[str, Any]] = mapped_column(JSON, comment="不可变策略包正文")
    inputs: Mapped[dict[str, Any]] = mapped_column(JSON, comment="接受时固定的输入")
    permissions: Mapped[list[str]] = mapped_column(
        JSON, default=list, comment="接受时固定的权限快照"
    )
    status: Mapped[str] = mapped_column(String(24), default=RunStatus.QUEUED, comment="业务状态")
    dispatch_state: Mapped[str] = mapped_column(
        String(16), default="PENDING", comment="后台派发状态"
    )
    attempt: Mapped[int] = mapped_column(Integer, default=0, comment="执行尝试序号")
    max_attempts: Mapped[int] = mapped_column(
        Integer, default=3, server_default="3", comment="最大尝试次数"
    )
    attempt_token: Mapped[str | None] = mapped_column(String(64), comment="当前尝试隔离令牌")
    lease_until: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="当前租约截止时间；UTC"
    )
    deadline: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="执行截止时间；UTC，NULL表示Agent无总时限"
    )
    as_of_time: Mapped[datetime] = mapped_column(DATETIME(fsp=6), comment="固定证据截止时间；UTC")
    next_attempt_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), comment="下次尝试时间；UTC")
    last_dispatch_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="最近派发时间；UTC"
    )
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON, comment="固定结果正文")
    fallback_result: Mapped[JsonObject | None] = mapped_column(
        JSON(none_as_null=True), nullable=True, comment="终态固定的兜底结果；不覆盖真实执行结果"
    )
    trace: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, comment="脱敏执行轨迹")
    error: Mapped[dict[str, Any] | None] = mapped_column(JSON, comment="脱敏错误事实")
    pause_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, comment="人工暂停载荷")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )
    completed_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), comment="完成时间；UTC")


class RunSnapshot(Base):
    """首次成功消费的数据不可覆盖；重试读取同一证据。"""

    __tablename__ = "run_snapshot"
    __table_args__ = (
        UniqueConstraint("run_id", "snapshot_key"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "固定来源快照",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    run_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "run.id"},
        index=True,
        comment="运行内部键",
    )
    snapshot_key: Mapped[str] = mapped_column(String(200), comment="运行内固定证据键")
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, comment="固定业务载荷")
    attempt: Mapped[int] = mapped_column(Integer, comment="执行尝试序号")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )


class RunAttempt(Base):
    """保留每次领取与结束状态，便于故障和重试审计。"""

    __tablename__ = "run_attempt"
    __table_args__ = (
        UniqueConstraint("run_id", "attempt"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "Worker 尝试证据",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    run_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "run.id"},
        comment="运行内部键",
    )
    attempt: Mapped[int] = mapped_column(Integer, comment="执行尝试序号")
    token: Mapped[str] = mapped_column(String(64), comment="尝试隔离令牌")
    status: Mapped[str] = mapped_column(String(24), comment="业务状态")
    started_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), comment="开始时间；UTC")
    ended_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), comment="结束时间；UTC")
    environment: Mapped[dict[str, Any] | None] = mapped_column(
        JSON, comment="领取进程与运行依赖环境快照"
    )
    failure_evidence: Mapped[dict[str, Any] | None] = mapped_column(JSON, comment="固定失败证据")
