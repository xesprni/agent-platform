"""Doris 源端范围授权与 Profile 分离，避免普通编辑自行扩大数据权限。"""

from sqlalchemy import JSON, Boolean, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agent_platform.bootstrap.database import Base
from agent_platform.bootstrap.identifiers import internal_id_type


class DorisGrant(Base):
    """每租户每连接每库一个实时授权；列集合必须显式列举，禁止通配。"""

    __tablename__ = "doris_grant"
    __table_args__ = (
        UniqueConstraint("tenant_id", "connection_id", "database_name"),
        {
            "mysql_engine": "InnoDB",
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_bin",
            "comment": "旧 Doris 实时授权",
        },
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, comment="可信租户命名空间")
    connection_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "data_connection.id"},
        comment="连接内部键",
    )
    database_name: Mapped[str] = mapped_column(String(64), comment="外部数据库名称")
    tables: Mapped[dict[str, list[str]]] = mapped_column(JSON, comment="授权表集合")
    source_isolation: Mapped[str] = mapped_column(String(30), comment="来源隔离模式")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, comment="是否允许新使用")
