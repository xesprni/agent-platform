"""租户内角色、显式委派和安全锁锚点；由授权服务维护同租户不变量。"""

from datetime import datetime

from sqlalchemy import JSON, Boolean, Integer, String, UniqueConstraint
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from agent_platform.bootstrap.database import Base, new_id, utcnow
from agent_platform.bootstrap.identifiers import PublicUUID, internal_id_type


class Role(Base):
    """权限组合；受保护模板只能由受控初始化登记。"""

    __tablename__ = "access_role"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "角色与不可变能力上限",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    uid: Mapped[str] = mapped_column(
        PublicUUID(), default=new_id, unique=True, comment="角色公开UUID"
    )
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, comment="可信租户命名空间")
    code: Mapped[str] = mapped_column(String(80), comment="租户内稳定角色代码")
    name: Mapped[str] = mapped_column(String(120), comment="角色显示名称")
    description: Mapped[str] = mapped_column(String(1000), default="", comment="角色职责说明")
    kind: Mapped[str] = mapped_column(String(20), default="human", comment="适用主体human/service")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, comment="是否参与当前授权")
    permission_ceiling: Mapped[list[str]] = mapped_column(
        JSON, default=list, comment="创建时固定的自定义角色能力上限"
    )
    protected: Mapped[bool] = mapped_column(
        Boolean, default=False, comment="管理及模板角色受控维护"
    )
    revision: Mapped[int] = mapped_column(Integer, default=1, comment="乐观锁修订")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )


class RolePermission(Base):
    """角色内有限权限目录成员；不接受通配符。"""

    __tablename__ = "access_role_permission"
    __table_args__ = (
        UniqueConstraint("role_id", "permission_code", name="uniq_access_role_permission"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "角色有限能力成员",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    role_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "access_role.id"},
        comment="角色内部键",
    )
    permission_code: Mapped[str] = mapped_column(
        String(80), comment="有限目录的能力代码"
    )


class IdentityRole(Base):
    """同租户主体与角色绑定；角色模式的唯一权限来源。"""

    __tablename__ = "identity_role"
    __table_args__ = (
        UniqueConstraint("identity_id", "role_id", name="uniq_identity_role"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "同租户身份角色绑定",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    identity_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "identity.id"},
        comment="主体内部键",
    )
    role_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "access_role.id"},
        comment="角色内部键",
    )
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, comment="可信租户命名空间")


class RoleDelegation(Base):
    """可向他人分配的目标角色；不产生委派者本人的业务能力。"""

    __tablename__ = "role_delegation"
    __table_args__ = (
        UniqueConstraint("grantor_role_id", "target_role_id", name="uniq_role_delegation"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "显式角色委派",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    grantor_role_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "access_role.id"},
        comment="委派方角色内部键",
    )
    target_role_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "access_role.id"},
        comment="允许分配的角色内部键",
    )


class TenantSecurityPolicy(Base):
    """本租户安全变更串行锁锚点；缺省读取不隐式写入。"""

    __tablename__ = "tenant_security_policy"
    __table_args__ = {
        "mysql_engine": "InnoDB",
        "mysql_charset": "utf8mb4",
        "mysql_collate": "utf8mb4_bin",
        "comment": "安全策略与租户串行锁",
    }
    tenant_id: Mapped[str] = mapped_column(String(64), primary_key=True, comment="可信租户命名空间")
    revision: Mapped[int] = mapped_column(Integer, default=1, comment="安全策略乐观锁修订")
    options: Mapped[dict[str, int]] = mapped_column(
        JSON, default=dict, comment="经SecurityPolicyOptions验证的配置"
    )


class AccessOperation(Base):
    """一次秘密操作回执；只保存摘要，未知响应不能重新签发秘密。"""

    __tablename__ = "access_operation"
    __table_args__ = (
        UniqueConstraint("tenant_id", "operation_id"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "安全操作防重回执",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    tenant_id: Mapped[str] = mapped_column(String(64), comment="可信租户命名空间")
    operation_id: Mapped[str] = mapped_column(PublicUUID(), comment="调用方防重操作UUID")
    actor_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "identity.id"},
        comment="真实操作者内部键",
    )
    action: Mapped[str] = mapped_column(String(80), comment="安全操作种类")
    request_digest: Mapped[str] = mapped_column(String(64), comment="无秘密业务输入SHA256摘要")
    resource_id: Mapped[str] = mapped_column(PublicUUID(), comment="已操作资源公开UUID")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="创建时间；UTC"
    )
