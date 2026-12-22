"""用户、服务身份与可撤销 API key 持久化。"""

from datetime import datetime

from sqlalchemy import JSON, Boolean, Integer, String, UniqueConstraint, literal
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from agent_platform.bootstrap.database import Base, new_id, utcnow
from agent_platform.bootstrap.identifiers import PublicUUID, internal_id_type
from agent_platform.modules.identity.constants import AuthorizationMode, CredentialState


class Identity(Base):
    """密码使用 Argon2；权限在每个请求重新读取。"""

    __tablename__ = "identity"
    __table_args__ = (
        UniqueConstraint("tenant_id", "username"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "用户与服务身份",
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
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, comment="可信租户命名空间")
    username: Mapped[str] = mapped_column(String(120), comment="租户内用户名")
    display_name: Mapped[str] = mapped_column(
        String(120), default="", server_default=literal(""), comment="账号显示名称"
    )
    revision: Mapped[int] = mapped_column(
        Integer, default=1, server_default="1", comment="管理状态乐观锁修订"
    )
    is_admin: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="0", comment="人工账号是否为管理员"
    )
    credential_epoch: Mapped[int] = mapped_column(
        Integer, default=1, server_default="1", comment="凭据撤销代数"
    )
    credential_state: Mapped[str] = mapped_column(
        String(20),
        default=CredentialState.READY,
        server_default=CredentialState.READY,
        comment="READY/INVITED/RESET_REQUIRED",
    )
    authz_mode: Mapped[str] = mapped_column(
        String(20),
        default=AuthorizationMode.LEGACY,
        server_default=AuthorizationMode.LEGACY,
        comment="人工simple；服务legacy/roles；唯一权限来源",
    )
    service_purpose: Mapped[str | None] = mapped_column(
        String(20), comment="internal/application；人工为空"
    )
    locked_until: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="临时认证锁定截止；UTC"
    )
    auth_failure_window_start: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="密码及第二因素合并失败窗口起点UTC"
    )
    auth_failure_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", comment="五分钟窗口内认证失败次数"
    )
    last_login_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="最近完成登录时间；UTC"
    )
    kind: Mapped[str] = mapped_column(String(20), default="human", comment="资源或执行类型")
    password_hash: Mapped[str | None] = mapped_column(String(255), comment="Argon2密码摘要")
    permissions: Mapped[list[str]] = mapped_column(JSON, comment="实时权限集合")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, comment="是否允许新使用")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )
    theme_preferences: Mapped[dict[str, str] | None] = mapped_column(
        JSON(none_as_null=True), deferred=True, comment="本人管理台主题偏好，空值使用默认主题"
    )
    theme_revision: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", deferred=True, comment="主题偏好独立修订号"
    )


class ApiKey(Base):
    """仅存 SHA256 摘要，明文只在创建时返回一次。"""

    __tablename__ = "api_key"
    __table_args__ = {
        "mysql_engine": "InnoDB",
        "mysql_charset": "utf8mb4",
        "mysql_collate": "utf8mb4_bin",
        "comment": "服务凭据摘要",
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
    identity_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "identity.id"},
        index=True,
        comment="所属身份内部键",
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, comment="服务密钥SHA256摘要")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, comment="是否允许新使用")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )
