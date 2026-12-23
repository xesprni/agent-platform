"""Agent 元数据与资产版本；执行权威状态复用统一 run 表。"""

from datetime import datetime

from sqlalchemy import (
    DECIMAL,
    JSON,
    Boolean,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from agent_platform.bootstrap.database import Base, new_id, utcnow
from agent_platform.bootstrap.identifiers import PublicUUID, internal_id_type
from agent_platform.modules.policies.schemas import JsonObject


class AgentProfile(Base):
    """名称/启停独立于不可变配置，草稿和生效版本各有指针。"""

    __tablename__ = "agent_profile"
    __table_args__ = {
        "mysql_engine": "InnoDB",
        "mysql_charset": "utf8mb4",
        "mysql_collate": "utf8mb4_bin",
        "comment": "Agent 配置入口",
    }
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
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, comment="可信租户命名空间")
    owner_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "identity.id"},
        comment="所有者内部键",
    )
    visibility: Mapped[str] = mapped_column(
        String(16), default="tenant", server_default="tenant", comment="资源可见范围"
    )
    name: Mapped[str] = mapped_column(String(120), comment="资源显示名称")
    description: Mapped[str] = mapped_column(Text, default="", comment="资源说明")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, comment="是否允许新使用")
    revision: Mapped[int] = mapped_column(Integer, default=1, comment="修订号")
    active_revision: Mapped[int | None] = mapped_column(Integer, comment="当前生效修订号")
    deleted_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), nullable=True, comment="软删除时间；UTC；为空表示未删除"
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )


class AgentProfileRevision(Base):
    """发布后不可变；运行固定config/digest，历史原文只读，执行只接受最新格式。"""

    __tablename__ = "agent_profile_revision"
    __table_args__ = (
        UniqueConstraint("profile_id", "revision"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "Agent 配置修订",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    profile_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "agent_profile.id"},
        comment="Agent配置内部键",
    )
    revision: Mapped[int] = mapped_column(Integer, comment="修订号")
    schema_version: Mapped[int] = mapped_column(
        Integer, default=4, server_default="4", comment="正文格式版本号"
    )
    config: Mapped[JsonObject] = mapped_column(JSON, comment="不含秘密的固定配置正文")
    digest: Mapped[str] = mapped_column(String(64), comment="规范化内容摘要")
    dependency_bindings: Mapped[JsonObject | None] = mapped_column(
        JSON, nullable=True, comment="公开依赖标识及固定版本绑定"
    )
    published: Mapped[bool] = mapped_column(Boolean, default=False, comment="该修订是否已发布")
    creator_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "identity.id"},
        comment="修订创建者内部键",
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )


class AgentAsset(Base):
    """模型/MCP 连接与 Skill 的统一元信息；密钥独立加密且不进入 config。"""

    __tablename__ = "agent_asset"
    __table_args__ = (
        Index("ix_agent_asset_tenant_kind", "tenant_id", "kind"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "模型/MCP/Skill 资产",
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
    kind: Mapped[str] = mapped_column(String(20), comment="资源或执行类型")
    name: Mapped[str] = mapped_column(String(120), comment="资源显示名称")
    description: Mapped[str] = mapped_column(Text, default="", comment="资源说明")
    revision: Mapped[int] = mapped_column(Integer, default=1, comment="修订号")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, comment="是否允许新使用")
    encrypted_credential: Mapped[str | None] = mapped_column(Text, comment="受控凭据密文")
    deleted_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), nullable=True, comment="软删除时间；UTC；为空表示未删除"
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )


class AgentAssetRevision(Base):
    """资产版本可固定引用，运行快照也记录所用内容摘要。"""

    __tablename__ = "agent_asset_revision"
    __table_args__ = (
        UniqueConstraint("asset_id", "revision"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "资产不可变修订",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    asset_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "agent_asset.id"},
        comment="资产内部键",
    )
    revision: Mapped[int] = mapped_column(Integer, comment="修订号")
    config: Mapped[JsonObject] = mapped_column(JSON, comment="不含秘密的固定配置正文")
    digest: Mapped[str] = mapped_column(String(64), comment="规范化内容摘要")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )


class AgentThread(Base):
    """active_run_id 是同一 thread 的单写入者锁；未知旧 worker 不直接接管。"""

    __tablename__ = "agent_thread"
    __table_args__ = (
        UniqueConstraint("tenant_id", "actor_id", "profile_id", "creation_key_digest", name="uq_agent_thread_creation_key"),
        Index("ix_agent_thread_active_run", "active_run_id"),
        Index("ix_agent_thread_owner", "tenant_id", "actor_id", "created_at"),
        Index("ix_agent_thread_purge_due", "purge_state", "purge_lease_until"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "会话与清理状态",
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
    profile_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "agent_profile.id"},
        comment="Agent配置内部键",
    )
    title: Mapped[str] = mapped_column(String(120), comment="会话标题")
    creation_key_digest: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="会话创建幂等键摘要；旧调用为空"
    )
    creation_input_digest: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="原始创建请求摘要；不包含动态发布指针"
    )
    profile_revision: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="固定Agent修订号"
    )
    policy_id: Mapped[int | None] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "policy.id"},
        comment="策略内部键",
    )
    policy_context: Mapped[JsonObject | None] = mapped_column(
        JSON, nullable=True, comment="固定策略公开上下文"
    )
    active_run_id: Mapped[int | None] = mapped_column(
        internal_id_type(), comment="当前占用运行内部键；由应用维护"
    )
    checkpoint_generation: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", comment="检查点隔离代次"
    )
    purge_state: Mapped[str] = mapped_column(
        String(16), default="ACTIVE", server_default="ACTIVE", comment="清理状态"
    )
    purge_phase: Mapped[str | None] = mapped_column(String(16), comment="清理阶段")
    purge_cursor: Mapped[int | None] = mapped_column(internal_id_type(), comment="内部清理续扫游标")
    purge_reason: Mapped[str | None] = mapped_column(Text, comment="清理原因")
    purge_requested_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="清理申请时间；UTC"
    )
    purge_completed_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="清理完成时间；UTC"
    )
    purge_claim_token: Mapped[str | None] = mapped_column(String(36), comment="清理领取隔离令牌")
    purge_lease_until: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="清理租约截止时间；UTC"
    )
    purge_error_code: Mapped[str | None] = mapped_column(String(64), comment="清理错误码")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )


class AgentThreadPurgeTarget(Base):
    """冻结后分批发现的 SDK 清理清单；唯一键全局去重，不把无限列表存 JSON。"""

    __tablename__ = "agent_thread_purge_target"
    __table_args__ = (
        UniqueConstraint("thread_id", "kind", "target_key"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "冻结清理目标",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    thread_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "agent_thread.id"},
        comment="会话内部键",
    )
    kind: Mapped[str] = mapped_column(String(16), comment="资源或执行类型")
    target_key: Mapped[str] = mapped_column(String(64), comment="冻结SDK清理目标标识")


class AgentRun(Base):
    """统一 run 的扩展索引，不重复维护 execution_status。"""

    __tablename__ = "agent_run"
    __table_args__ = (
        UniqueConstraint("thread_id", "request_key"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "Agent 运行扩展",
        },
    )
    run_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "run.id"},
        primary_key=True,
        autoincrement=False,
        comment="运行内部键",
    )
    thread_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "agent_thread.id"},
        index=True,
        comment="会话内部键",
    )
    request_key: Mapped[str] = mapped_column(String(120), comment="请求幂等键")
    input_digest: Mapped[str] = mapped_column(String(64), comment="输入内容摘要")
    profile_revision: Mapped[int] = mapped_column(Integer, comment="固定Agent修订号")
    resume_payload: Mapped[JsonObject | None] = mapped_column(JSON, comment="恢复输入载荷")
    event_sequence: Mapped[int] = mapped_column(Integer, default=0, comment="运行内事件序号")
    writer_stopped: Mapped[bool] = mapped_column(
        Boolean, default=True, comment="已确认旧写入者停止"
    )
    model_calls: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", comment="已预留模型调用次数"
    )
    tool_calls: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", comment="已预留工具调用次数"
    )
    tokens_reserved: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", comment="累计预留令牌数"
    )
    # 与活动截止时间采用相同的微秒精度；读回 float 以兼容耗时累加及 timedelta。
    execution_seconds: Mapped[float] = mapped_column(
        DECIMAL(18, 6, asdecimal=False), default=0, server_default="0.000000",
        comment="累计执行耗时；秒",
    )
    tool_catalog: Mapped[JsonObject | None] = mapped_column(JSON, comment="固定可调用工具目录")
    budget_deadline: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="预算截止时间；UTC"
    )
    worker_host: Mapped[str | None] = mapped_column(String(64), comment="所属Worker主机")
    worker_pid: Mapped[int | None] = mapped_column(Integer, comment="所属Worker进程号")
    worker_process_started_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="Worker进程创建时间；UTC"
    )
    worker_attempt: Mapped[int | None] = mapped_column(Integer, comment="当前Worker尝试序号")
    worker_registered_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="Worker身份登记时间；UTC"
    )
    checkpoint_id: Mapped[str | None] = mapped_column(
        String(64), comment="包含隔离代次的SDK线程键；不是检查点版本号"
    )
    recovery_requested: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="0", comment="是否请求恢复"
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )


class AgentMessage(Base):
    """页面消息与 checkpoint 分离，恢复以 SDK checkpoint 为准。"""

    __tablename__ = "agent_message"
    __table_args__ = (
        Index("ix_agent_message_thread_id", "thread_id", "id"),
        Index("ix_agent_message_thread_created", "thread_id", "created_at"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "页面持久消息",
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
    thread_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "agent_thread.id"},
        comment="会话内部键",
    )
    run_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "run.id"},
        index=True,
        comment="运行内部键",
    )
    role: Mapped[str] = mapped_column(String(20), comment="消息角色")
    content: Mapped[str] = mapped_column(Text, comment="内容正文")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )


class AgentEvent(Base):
    """持久 SSE 事件支持 Last-Event-ID；序号在 run 行锁下分配。"""

    __tablename__ = "agent_event"
    __table_args__ = (
        UniqueConstraint("run_id", "sequence"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "持久 SSE 事件",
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
    sequence: Mapped[int] = mapped_column(Integer, comment="父运行内事件序号")
    type: Mapped[str] = mapped_column(String(40), comment="事件类型")
    payload: Mapped[JsonObject] = mapped_column(JSON, comment="固定业务载荷")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )


class AgentToolReceipt(Base):
    """工具回执与规则副作用同事务保存，checkpoint 重放不会重复创建草稿。"""

    __tablename__ = "agent_tool_receipt"
    __table_args__ = (
        UniqueConstraint("run_id", "tool_call_id"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "工具幂等回执",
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
    tool_call_id: Mapped[str] = mapped_column(String(160), comment="运行内工具调用标识")
    input_digest: Mapped[str] = mapped_column(String(64), comment="输入内容摘要")
    result: Mapped[JsonObject] = mapped_column(JSON, comment="固定结果正文")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )
