"""权威结果投递与逐次回执；外部确认与平台事务之间允许未知，不能伪造回滚。"""

from datetime import datetime
from enum import StrEnum
from typing import Final

from sqlalchemy import JSON, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column, validates

from agent_platform.bootstrap.database import Base, new_id, utcnow
from agent_platform.bootstrap.identifiers import PublicUUID, internal_id_type
from agent_platform.modules.policies.schemas import JsonObject


class DeliveryErrors:
    """投递状态流与适配器共用的固定业务拒绝码。"""

    MYSQL_LEGACY_TARGET: Final = "MYSQL_OUTPUT_LEGACY_TARGET"
    WALLET_CONTRACT: Final = "WALLET_WITHDRAW_RESULT_INVALID"


class DeliveryStatus(StrEnum):
    """结果计算成功与外部发送成功独立；UNKNOWN保留可能已发送事实。"""

    PENDING = "PENDING"
    SENDING = "SENDING"
    RETRY_WAIT = "RETRY_WAIT"
    SENT = "SENT"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"
    EXPIRED = "EXPIRED"


class ResultDelivery(Base):
    """一个运行的每个固定输出目标只有一个事件；租约令牌限制迟到确认。"""

    __tablename__ = "result_delivery"

    @property
    def public_run_id(self) -> str:
        """自定义消息的运行关联保存在目标快照，平台历史事件内含运行 ID。"""
        identifier = self.target.get("run_uid") or self.payload["run_id"]
        return str(identifier)

    __table_args__ = (
        UniqueConstraint("tenant_id", "run_id", "output_id"),
        Index("ix_result_delivery_next", "next_attempt_at", "status", "id"),
        Index("ix_result_delivery_created", "tenant_id", "created_at", "id"),
        Index("ix_result_delivery_destination", "tenant_id", "destination_uid", "created_at", "id"),
        Index("ix_result_delivery_due", "status", "next_attempt_at", "lease_until"),
        Index("ix_result_delivery_policy", "tenant_id", "policy_id", "created_at"),
        Index("ix_result_delivery_run", "tenant_id", "run_id"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "新结果投递意图",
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
    run_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "run.id"},
        comment="运行内部键",
    )
    actor_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "identity.id"},
        comment="操作者内部键",
    )
    policy_id: Mapped[int | None] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "policy.id"},
        comment="策略内部键",
    )
    policy_version: Mapped[int | None] = mapped_column(Integer, comment="固定策略版本号")
    output_id: Mapped[str] = mapped_column(String(64), comment="策略内输出标识")
    kind: Mapped[str] = mapped_column(String(16), comment="资源或执行类型")
    event_id: Mapped[str] = mapped_column(String(80), comment="稳定外部事件标识")
    last_attempt_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="最近一次实际投递尝试开始时间；UTC"
    )
    destination_uid: Mapped[str | None] = mapped_column(String(36), comment="冻结目标公开标识")

    @validates("target")
    def _project_destination(self, key: str, target: JsonObject) -> JsonObject:
        """只从固定目标建立目录投影，不追随之后的目标修订。"""
        uid = target.get("destination_id")
        self.destination_uid = uid if isinstance(uid, str) and len(uid) == 36 else None
        return target

    target: Mapped[JsonObject] = mapped_column(JSON, comment="固定输出配置与连接快照")
    payload: Mapped[JsonObject] = mapped_column(JSON, comment="固定业务载荷")
    redis_command: Mapped[JsonObject | None] = mapped_column(JSON, comment="固定Redis命令")
    payload_digest: Mapped[str] = mapped_column(String(64), comment="载荷内容摘要")
    status: Mapped[str] = mapped_column(
        String(20), default=DeliveryStatus.PENDING, comment="业务状态"
    )
    attempt: Mapped[int] = mapped_column(Integer, default=0, comment="执行尝试序号")
    max_attempts: Mapped[int] = mapped_column(Integer, comment="最大尝试次数")
    token: Mapped[str | None] = mapped_column(String(64), comment="尝试隔离令牌")
    lease_until: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="当前租约截止时间；UTC"
    )
    next_attempt_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), comment="下次尝试时间；UTC")
    deadline: Mapped[datetime] = mapped_column(DATETIME(fsp=6), comment="执行截止时间；UTC")
    expires_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), comment="失效时间；UTC")
    error_code: Mapped[str | None] = mapped_column(String(80), comment="机器错误码")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )
    sent_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="外部发送确认时间；UTC"
    )


class DeliveryAttempt(Base):
    """每个发送尝试都先持久登记，故障不丢失前次未知或错误证据。"""

    __tablename__ = "result_delivery_attempt"
    __table_args__ = (
        UniqueConstraint("delivery_id", "attempt"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "投递尝试",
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
    delivery_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "result_delivery.id"},
        index=True,
        comment="投递意图内部键",
    )
    attempt: Mapped[int] = mapped_column(Integer, comment="执行尝试序号")
    status: Mapped[str] = mapped_column(String(20), comment="业务状态")
    started_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), comment="开始时间；UTC")
    ended_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), comment="结束时间；UTC")
    error_code: Mapped[str | None] = mapped_column(String(80), comment="机器错误码")
    receipt: Mapped[JsonObject | None] = mapped_column(JSON, comment="固定外部确认回执")


class DeliveryRetry(Base):
    """人工补投幂等回执，同键返回第一次接受事实，不能重复扩展预算。"""

    __tablename__ = "result_delivery_retry"
    __table_args__ = (
        UniqueConstraint("tenant_id", "actor_id", "idempotency_key"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "人工补投幂等回执",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    tenant_id: Mapped[str] = mapped_column(String(64), comment="可信租户命名空间")
    actor_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "identity.id"},
        comment="操作者内部键",
    )
    delivery_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "result_delivery.id"},
        comment="投递意图内部键",
    )
    idempotency_key: Mapped[str] = mapped_column(String(120), comment="请求幂等键")
    request_digest: Mapped[str] = mapped_column(String(64), comment="规范化请求摘要")
    response: Mapped[JsonObject] = mapped_column(JSON, comment="固定公开响应")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )
