"""应用与固定运行授权ORM；秘密摘要只存在已有ApiKey表。"""

from datetime import datetime

from sqlalchemy import DECIMAL, JSON, Boolean, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from agent_platform.bootstrap.database import Base, new_id, utcnow
from agent_platform.bootstrap.identifiers import PublicUUID, internal_id_type


class Application(Base):
    """专用service主体与外部client_id一一对应，资料及授权修订独立。"""

    __tablename__ = "application"
    __table_args__ = (
        Index("ix_application_tenant_created", "tenant_id", "created_at", "id"),
        {
            "comment": "外部应用配置",
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    uid: Mapped[str] = mapped_column(
        PublicUUID(), default=new_id, unique=True, comment="应用稳定公开UUID"
    )
    tenant_id: Mapped[str] = mapped_column(String(64), comment="可信租户命名空间")
    name: Mapped[str] = mapped_column(String(120), comment="应用显示名称")
    description: Mapped[str] = mapped_column(String(1000), default="", comment="应用职责说明")
    service_identity_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "identity.id"},
        unique=True,
        comment="独占service主体内部键",
    )
    owner_identity_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "identity.id"},
        comment="人工负责人内部键",
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, comment="是否允许当前请求与新外部动作"
    )
    revision: Mapped[int] = mapped_column(Integer, default=1, comment="管理CAS修订")
    authz_revision: Mapped[int] = mapped_column(
        Integer, default=1, comment="scope和资源授权修订；旧JWT失效"
    )
    scopes: Mapped[list[str]] = mapped_column(JSON, default=list, comment="允许的有限scope集合")
    budgets: Mapped[dict[str, int]] = mapped_column(JSON, comment="类型化跨进程预算")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )
    last_used_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="最近调用时间；UTC"
    )


class ApplicationCredential(Base):
    """ApiKey的强关联元数据，无第二份摘要或可恢复秘密。"""

    __tablename__ = "application_credential"
    __table_args__ = (
        Index("ix_application_credential_application", "application_id", "expires_at"),
        {
            "comment": "应用凭据元数据",
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    uid: Mapped[str] = mapped_column(
        PublicUUID(), default=new_id, unique=True, comment="凭据公开UUID"
    )
    application_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "application.id"},
        comment="所属应用内部键",
    )
    api_key_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "api_key.id"},
        unique=True,
        comment="唯一秘密摘要所在ApiKey内部键",
    )
    name: Mapped[str] = mapped_column(String(120), comment="凭据用途名称")
    fingerprint: Mapped[str] = mapped_column(String(16), comment="非秘密指纹用于核验")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, comment="凭据是否允许新的开放请求")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="当前凭据截止；空表示长期有效"
    )
    legacy_expires_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="简化前的到期时间，仅作历史保留"
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), comment="撤销时间；UTC")
    last_used_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="最近调用时间；UTC"
    )


class ApplicationPolicyGrant(Base):
    """具体策略的执行与读取能力；空路径只允许摘要。"""

    __tablename__ = "application_policy_grant"
    __table_args__ = (
        UniqueConstraint("application_id", "policy_id", name="uniq_application_policy_grant"),
        {
            "comment": "具体策略及结果字段授权",
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    application_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "application.id"},
        comment="应用内部键",
    )
    policy_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "policy.id"},
        comment="策略内部键",
    )
    can_execute: Mapped[bool] = mapped_column(Boolean, default=False, comment="是否可接受执行")
    can_read: Mapped[bool] = mapped_column(Boolean, default=False, comment="是否可读本应用运行")
    allowed_output_paths: Mapped[list[str]] = mapped_column(
        JSON, default=list, comment="有界JSON Pointer叶子路径"
    )


class RunAccessContext(Base):
    """与Run同事务固定的应用归属、接受能力、输出类型与预算。"""

    __tablename__ = "run_access_context"
    __table_args__ = (
        Index("ix_run_access_deadline_tenant_app", "deadline", "tenant_id", "application_id", "run_id"),
        Index("ix_run_access_application_policy", "application_id", "policy_id", "run_id"),
        {
            "comment": "运行固定授权上限",
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
        },
    )
    run_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "run.id"},
        primary_key=True,
        autoincrement=False,
        comment="共享Run内部主键",
    )
    tenant_id: Mapped[str] = mapped_column(String(64), comment="可信租户命名空间")
    application_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "application.id"},
        comment="接受应用内部键",
    )
    credential_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "application_credential.id"},
        comment="签发来源；普通轮换不取消既有运行",
    )
    policy_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "policy.id"},
        comment="接受时固定目标策略内部键",
    )
    authz_revision: Mapped[int] = mapped_column(Integer, comment="接受时授权修订，仅用于追溯")
    scopes: Mapped[list[str]] = mapped_column(JSON, comment="请求scope接受上限")
    allowed_output_paths: Mapped[list[str]] = mapped_column(JSON, comment="接受时字段上限")
    fixed_projection: Mapped[dict[str, object]] = mapped_column(
        JSON, comment="接受时有限输出类型边界，不含bundle"
    )
    budgets: Mapped[dict[str, int]] = mapped_column(JSON, comment="接受时固定预算")
    deadline: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), comment="接受时固定截止；重试不延长"
    )


class ApplicationRateBucket(Base):
    """全入口、租户和应用有限桶；数据库时钟与行锁提供跨实例原子性。"""

    __tablename__ = "application_rate_bucket"
    __table_args__ = {
        "comment": "跨实例持久令牌桶",
        "mysql_engine": "InnoDB",
        "mysql_charset": "utf8mb4",
        "mysql_collate": "utf8mb4_bin",
    }
    key: Mapped[str] = mapped_column(
        String(200), primary_key=True, comment="固定global/tenant/application用途键"
    )
    # 微秒级补充量除以 60 后仍需保留小数；现有计算以浮点秒和令牌余额相加。
    tokens: Mapped[float] = mapped_column(
        DECIMAL(18, 12, asdecimal=False), comment="剩余令牌，按受控容量封顶"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="最近补充时间；UTC"
    )
