"""触发器配置与运行归属使用平台ORM保存，不复制Workflow或应用秘密。"""

from datetime import datetime

from sqlalchemy import Boolean, Index, Integer, String, UniqueConstraint, text
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from agent_platform.bootstrap.database import Base, new_id, utcnow
from agent_platform.bootstrap.identifiers import PublicUUID, internal_id_type
from agent_platform.modules.workflow_triggers.schemas import TriggerKind


class WorkflowTrigger(Base):
    """HTTP/WS实例固定单一Workflow和接入应用，启停与接受共用行锁。"""

    __tablename__ = "workflow_trigger"
    __table_args__ = (
        UniqueConstraint("uid", name="uniq_workflow_trigger_uid"),
        UniqueConstraint("creation_key", name="uniq_workflow_trigger_creation_key"),
        Index("idx_workflow_trigger_application_id", "application_id"),
        Index("idx_workflow_trigger_directory", "tenant_id", "kind", "created_at", "id"),
        Index("idx_workflow_trigger_policy_id", "policy_id"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "Workflow入站触发器",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部主键"
    )
    uid: Mapped[str] = mapped_column(
        PublicUUID(),
        default=new_id,
        server_default=text("(UUID_TO_BIN(UUID()))"),
        comment="公开触发器UUID",
    )
    tenant_id: Mapped[str] = mapped_column(String(64), comment="可信租户")
    creation_key: Mapped[str] = mapped_column(String(64), comment="租户操作者创建幂等摘要")
    creation_input_digest: Mapped[str] = mapped_column(String(64), comment="首次创建参数摘要")
    kind: Mapped[TriggerKind] = mapped_column(String(24), comment="HTTP或WEBSOCKET")
    name: Mapped[str] = mapped_column(String(160), comment="实例名称")
    description: Mapped[str] = mapped_column(
        String(1000), default="", server_default=text("''"), comment="实例说明"
    )
    policy_id: Mapped[int] = mapped_column(
        internal_id_type(), info={"reference": "policy.id"}, comment="固定Workflow内部键"
    )
    application_id: Mapped[int] = mapped_column(
        internal_id_type(), info={"reference": "application.id"}, comment="认证接入应用内部键"
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("0"), comment="是否接受新事件"
    )
    revision: Mapped[int] = mapped_column(
        Integer, default=1, server_default=text("1"), comment="配置CAS修订"
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6),
        default=utcnow,
        server_default=text("CURRENT_TIMESTAMP(6)"),
        comment="创建时间UTC",
    )
    updated_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6),
        default=utcnow,
        server_default=text("CURRENT_TIMESTAMP(6)"),
        comment="最后修改时间UTC",
    )


class WorkflowTriggerRun(Base):
    """与正式Run同事务固定触发器归属，重试不能转移已接受运行。"""

    __tablename__ = "workflow_trigger_run"
    __table_args__ = (
        Index("idx_workflow_trigger_run_history", "trigger_id", "run_id"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "Workflow触发器运行归属",
        },
    )
    run_id: Mapped[int] = mapped_column(
        internal_id_type(),
        primary_key=True,
        autoincrement=False,
        info={"reference": "run.id"},
        comment="共享运行内部键",
    )
    trigger_id: Mapped[int] = mapped_column(
        internal_id_type(), info={"reference": "workflow_trigger.id"}, comment="触发器内部键"
    )
    trigger_revision: Mapped[int] = mapped_column(Integer, comment="接受时修订")
