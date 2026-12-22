"""Kafka 接收回执与结果 outbox；业务事实仍由 MySQL run 表提供。"""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.mysql import DATETIME, LONGBLOB
from sqlalchemy.orm import Mapped, mapped_column

from agent_platform.bootstrap.database import Base, new_id, utcnow
from agent_platform.bootstrap.identifiers import PublicUUID, internal_id_type
from agent_platform.modules.policies.schemas import JsonObject


class InboxStatus(StrEnum):
    """无效输入也明确持久化拒绝原因，不伪装为已接受评估。"""

    RECEIVED = "RECEIVED"
    SUBMIT_RETRY_WAIT = "SUBMIT_RETRY_WAIT"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    PARTIAL = "PARTIAL"
    IGNORED = "IGNORED"


class OutboxStatus(StrEnum):
    """发送中的租约过期可补发；外部消费方按 event_id 幂等。"""

    PENDING = "PENDING"
    SENDING = "SENDING"
    SENT = "SENT"


class KafkaInbox(Base):
    """topic 重建须更换 source_id，防止新数据重用旧 offset 身份。"""

    __tablename__ = "kafka_inbox"
    __table_args__ = (
        UniqueConstraint("tenant_id", "source_id", "topic", "partition", "offset"),
        Index("ix_kafka_inbox_run", "run_id"),
        Index("ix_kafka_inbox_tenant_policy", "tenant_id", "policy_id", "created_at", "id"),
        Index("ix_kafka_inbox_tenant_state", "tenant_id", "status", "created_at", "id"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "物理消息原文台账",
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
    actor_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "identity.id"},
        comment="操作者内部键",
    )
    source_id: Mapped[str] = mapped_column(String(80), comment="跨入口公开来源标识")
    subscription_id: Mapped[int | None] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "kafka_topic_subscription.id"},
        comment="Topic订阅内部键",
    )
    routing_mode: Mapped[str] = mapped_column(
        String(16), default="LEGACY", server_default="LEGACY", comment="消息路由模式"
    )
    topic: Mapped[str] = mapped_column(String(200), comment="外部Topic名称；区分大小写")
    partition: Mapped[int] = mapped_column(Integer, comment="消息分区编号")
    offset: Mapped[int] = mapped_column(BigInteger, comment="消息分区内偏移量")
    payload_digest: Mapped[str] = mapped_column(String(64), comment="载荷内容摘要")
    status: Mapped[str] = mapped_column(String(24), comment="业务状态")
    run_id: Mapped[int | None] = mapped_column(internal_id_type(), comment="运行内部键")
    error_code: Mapped[str | None] = mapped_column(String(80), comment="机器错误码")
    record_digest: Mapped[str | None] = mapped_column(String(64), comment="物理消息内容摘要")
    raw_value: Mapped[bytes | None] = mapped_column(
        LONGBLOB, deferred=True, comment="原始消息值字节"
    )
    raw_key: Mapped[bytes | None] = mapped_column(LONGBLOB, deferred=True, comment="原始消息键字节")
    raw_headers: Mapped[list[dict[str, str | None]] | None] = mapped_column(
        JSON, deferred=True, comment="原始消息头"
    )
    value_is_null: Mapped[bool | None] = mapped_column(
        Boolean, nullable=True, comment="原始消息值是否为墓碑"
    )
    payload_size: Mapped[int | None] = mapped_column(BigInteger, comment="消息原文大小；字节")
    metadata_size: Mapped[int | None] = mapped_column(BigInteger, comment="消息元数据大小；字节")
    storage_status: Mapped[str] = mapped_column(
        String(20), default="UNAVAILABLE", server_default="UNAVAILABLE", comment="原文持久化状态"
    )
    broker_timestamp: Mapped[int | None] = mapped_column(BigInteger, comment="消息代理时间；UTC")
    scenario: Mapped[str | None] = mapped_column(String(120), comment="业务场景标识")
    policy_id: Mapped[int | None] = mapped_column(internal_id_type(), comment="策略内部键")
    allowed_scenarios: Mapped[list[str] | None] = mapped_column(
        JSON, deferred=True, comment="允许的策略场景集合"
    )
    message_max_bytes: Mapped[int | None] = mapped_column(Integer, comment="消息正文大小上限；字节")
    submit_attempts: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", comment="提交尝试次数"
    )
    next_attempt_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="下次尝试时间；UTC"
    )
    updated_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), comment="更新时间；UTC")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )


class KafkaOutbox(Base):
    """稳定事件和结果快照落库后才发送；ack 与数据库提交间可重复但不丢失。"""

    __tablename__ = "kafka_outbox"
    __table_args__ = (
        UniqueConstraint("tenant_id", "destination_id", "run_id"),
        Index("ix_kafka_outbox_delivery", "destination_id", "status", "lease_until"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "Kafka outbox 结果输出",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    tenant_id: Mapped[str] = mapped_column(String(64), comment="可信租户命名空间")
    destination_id: Mapped[str] = mapped_column(String(64), comment="输出目标公开标识")
    run_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "run.id"},
        comment="运行内部键",
    )
    event_id: Mapped[str] = mapped_column(String(80), comment="稳定外部事件标识")
    topic: Mapped[str] = mapped_column(String(200), comment="外部Topic名称；区分大小写")
    payload: Mapped[JsonObject] = mapped_column(JSON, comment="固定业务载荷")
    status: Mapped[str] = mapped_column(
        String(20), default=OutboxStatus.PENDING, comment="业务状态"
    )
    token: Mapped[str | None] = mapped_column(String(64), comment="尝试隔离令牌")
    attempt: Mapped[int] = mapped_column(Integer, default=0, comment="执行尝试序号")
    lease_until: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="当前租约截止时间；UTC"
    )
    sent_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="外部发送确认时间；UTC"
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )


class KafkaMessageOperation(Base):
    """消息的独立操作与运行关联；不同消息可关联同一业务运行。"""

    __tablename__ = "kafka_message_operation"
    __table_args__ = (
        UniqueConstraint("message_id", "actor_id", "idempotency_key"),
        Index("ix_kafka_message_operation_message", "message_id", "created_at", "id"),
        Index("ix_kafka_message_operation_run", "run_id"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "人工恢复与运行关联",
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
    message_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "kafka_inbox.id"},
        comment="物理消息内部键",
    )
    route_id: Mapped[int | None] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "kafka_message_route.id"},
        comment="消息策略分支内部键",
    )
    actor_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "identity.id"},
        comment="操作者内部键",
    )
    idempotency_key: Mapped[str] = mapped_column(String(120), comment="请求幂等键")
    command_digest: Mapped[str] = mapped_column(String(64), comment="命令摘要")
    action: Mapped[str] = mapped_column(String(20), comment="操作类型")
    status: Mapped[str] = mapped_column(String(20), comment="业务状态")
    run_id: Mapped[int | None] = mapped_column(
        internal_id_type(),
        info={"reference": "run.id"},
        comment="运行内部键",
    )
    source_run_id: Mapped[int | None] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "run.id"},
        comment="来源运行内部键",
    )
    version_mode: Mapped[str | None] = mapped_column(String(20), comment="版本选择模式")
    error_code: Mapped[str | None] = mapped_column(String(80), comment="机器错误码")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )


class KafkaMessageAttempt(Base):
    """保留每次提交阶段的有限错误；与 Worker 的 RunAttempt 分开。"""

    __tablename__ = "kafka_message_attempt"
    __table_args__ = (
        UniqueConstraint("message_id", "attempt"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "单策略记录接受尝试",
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
    message_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "kafka_inbox.id"},
        comment="物理消息内部键",
    )
    actor_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "identity.id"},
        comment="操作者内部键",
    )
    attempt: Mapped[int] = mapped_column(Integer, comment="执行尝试序号")
    status: Mapped[str] = mapped_column(String(24), comment="业务状态")
    error_code: Mapped[str | None] = mapped_column(String(80), comment="机器错误码")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )
