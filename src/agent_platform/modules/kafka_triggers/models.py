"""Topic 订阅、不可变触发器修订与逐策略处理事实；原文仍由消息台账唯一保存。"""

from datetime import datetime

from sqlalchemy import JSON, Boolean, Index, Integer, String, UniqueConstraint, text
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from agent_platform.bootstrap.database import Base, new_id, utcnow
from agent_platform.bootstrap.identifiers import PublicUUID, internal_id_type
from agent_platform.modules.policies.schemas import JsonObject


class KafkaTopicSubscription(Base):
    """同租户连接与 Topic 共用稳定坐标身份、消费组和初始位置，修订不重置 offset。"""

    __tablename__ = "kafka_topic_subscription"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "connection_id", "topic", name="uq_kafka_subscription_source"
        ),
        Index("ix_kafka_subscription_tenant", "tenant_id", "id"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            # 触发器修改与接收在订阅行串行，修改路径可能只更新触发器而不写入订阅。
            "info": {"exclusive_on_update": True},
            "comment": "稳定 Topic 订阅",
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
    connection_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "data_connection.id"},
        comment="连接内部键",
    )
    connection_revision: Mapped[int] = mapped_column(Integer, comment="固定连接修订号")
    topic: Mapped[str] = mapped_column(
        String(200, collation="utf8mb4_bin"), comment="外部Topic名称；区分大小写"
    )
    source_id: Mapped[str] = mapped_column(String(80), unique=True, comment="跨入口公开来源标识")
    consumer_group: Mapped[str] = mapped_column(
        String(200), unique=True, comment="外部消费者组标识"
    )
    initial_position: Mapped[str] = mapped_column(String(16), comment="首次消费起点模式")
    partition_offsets: Mapped[dict[str, int]] = mapped_column(
        JSON, default=dict, comment="固定分区消费起点集合"
    )
    service_identity_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "identity.id"},
        comment="后台服务身份内部键",
    )
    revision: Mapped[int] = mapped_column(Integer, default=1, comment="修订号")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )


class KafkaTrigger(Base):
    """绑定策略的可管理资源；修改与接收均锁所属订阅，修订仅影响新消息。"""

    __tablename__ = "kafka_trigger"
    __table_args__ = (
        UniqueConstraint("subscription_id", "policy_id", name="uq_kafka_trigger_policy"),
        Index("ix_kafka_trigger_subscription", "subscription_id", "enabled", "id"),
        Index("ix_kafka_trigger_tenant", "tenant_id", "created_at", "id"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "逐策略触发器",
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
    name: Mapped[str] = mapped_column(String(160), comment="资源显示名称")
    message_schema: Mapped[JsonObject | None] = mapped_column(JSON, nullable=True, comment="消息正文Schema；缺省保留标准协议")
    routing_rule: Mapped[JsonObject | None] = mapped_column(
        JSON,
        nullable=True,
        server_default=text("NULL"),
        comment="消息字段路由条件；空值匹配全部",
    )
    subscription_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "kafka_topic_subscription.id"},
        comment="Topic订阅内部键",
    )
    policy_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "policy.id"},
        comment="策略内部键",
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, comment="是否允许新使用")
    revision: Mapped[int] = mapped_column(Integer, default=1, comment="修订号")
    service_identity_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "identity.id"},
        comment="后台服务身份内部键",
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )


class KafkaTriggerRevision(Base):
    """公开快照永久保存；不含密码、API key 或可变运行状态。"""

    __tablename__ = "kafka_trigger_revision"
    __table_args__ = (
        UniqueConstraint("trigger_id", "revision", name="uq_kafka_trigger_revision"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "触发器历史",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    tenant_id: Mapped[str] = mapped_column(String(64), comment="可信租户命名空间")
    trigger_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "kafka_trigger.id"},
        comment="消息触发器内部键",
    )
    revision: Mapped[int] = mapped_column(Integer, comment="修订号")
    definition: Mapped[JsonObject] = mapped_column(JSON, comment="触发器公开配置快照")
    content_digest: Mapped[str] = mapped_column(String(64), comment="规范化内容摘要")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )


class KafkaMessageRoute(Base):
    """首次命中集合中的一个固定策略任务；接受运行、尝试和恢复分别记录。"""

    __tablename__ = "kafka_message_route"
    __table_args__ = (
        UniqueConstraint("message_id", "trigger_id", name="uq_kafka_message_route"),
        Index("ix_kafka_route_due", "status", "next_attempt_at", "id"),
        Index("ix_kafka_route_policy", "tenant_id", "policy_id", "status", "created_at"),
        Index("ix_kafka_route_run", "tenant_id", "run_id"),
        Index("ix_kafka_route_trigger", "tenant_id", "trigger_id", "message_id"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "逐策略处理分支",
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
    trigger_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "kafka_trigger.id"},
        comment="消息触发器内部键",
    )
    trigger_name: Mapped[str] = mapped_column(String(160), comment="固定触发器名称")
    trigger_revision: Mapped[int] = mapped_column(Integer, comment="固定触发器修订号")
    policy_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "policy.id"},
        comment="策略内部键",
    )
    scenario: Mapped[str] = mapped_column(String(120), comment="业务场景标识")
    actor_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "identity.id"},
        comment="操作者内部键",
    )
    status: Mapped[str] = mapped_column(String(24), comment="业务状态")
    run_id: Mapped[int | None] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "run.id"},
        comment="运行内部键",
    )
    error_code: Mapped[str | None] = mapped_column(String(80), comment="机器错误码")
    submit_attempts: Mapped[int] = mapped_column(Integer, default=0, comment="提交尝试次数")
    next_attempt_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="下次尝试时间；UTC"
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="更新时间；UTC"
    )


class KafkaRouteAttempt(Base):
    """分支接受阶段有限尝试；不与历史消息尝试或 Worker 尝试混合编号。"""

    __tablename__ = "kafka_route_attempt"
    __table_args__ = (
        UniqueConstraint("route_id", "attempt", name="uq_kafka_route_attempt"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "分支接受尝试",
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
        index=True,
        info={"reference": "kafka_inbox.id"},
        comment="物理消息内部键",
    )
    route_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "kafka_message_route.id"},
        comment="消息策略分支内部键",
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
    input_evidence: Mapped[JsonObject | None] = mapped_column(JSON, nullable=True, comment="固定输入版本与安全字段诊断；旧记录为空")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )
