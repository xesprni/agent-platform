"""平台数据库地址与连接池策略。外部数据源仍由 ConnectorRegistry 独立管理。"""

from __future__ import annotations

from enum import StrEnum
from typing import Final

from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine


class DatabaseEngine(StrEnum):
    """应用库的部署选项，mssql 是 SQLAlchemy 的方言别名。"""

    MYSQL = "mysql"
    SQLSERVER = "sqlserver"

    @classmethod
    def _missing_(cls, value: object) -> DatabaseEngine | None:
        return cls.SQLSERVER if value == "mssql" else None


ODBC_DRIVER: Final = "ODBC Driver 18 for SQL Server"


def application_url(value: str, engine: DatabaseEngine, driver: str = ODBC_DRIVER) -> str:
    """验证显式库名与驱动，保留 URL 的密码转义。错误中不回显原地址或 ODBC 参数。"""
    try:
        url = make_url(value)
    except Exception:
        raise ValueError("数据库 URL 格式无效") from None
    if engine is DatabaseEngine.MYSQL:
        if url.drivername != "mysql+asyncmy" or not url.database or not url.username:
            raise ValueError("MySQL 业务数据库必须使用 mysql+asyncmy 并明确账号与库名")
        return value
    if (
        url.drivername != "mssql+aioodbc"
        or not url.database
        or not url.username
        or not url.password
    ):
        raise ValueError("SQL Server 必须使用 mssql+aioodbc 并明确账号、密码与库名")
    query = url.query
    if not set(query) <= {
        "driver",
        "Encrypt",
        "TrustServerCertificate",
        "HostNameInCertificate",
        "dsn",
        "LongAsMax",
    } or any(not isinstance(v, str) for v in query.values()):
        raise ValueError("SQL Server URL 参数无效，凭据须位于 URL 的账号部分")
    if any(
        char in component
        for component in (url.host or "", url.username, url.database, url.password, *query.values())
        for char in ("\x00", "\r", "\n")
    ):
        raise ValueError("SQL Server 配置不能包含控制字符")
    if bool(url.host) == bool(query.get("dsn")) or (query.get("dsn") and url.port):
        raise ValueError("SQL Server 须明确指定主机或单个 ODBC DSN")
    if query.get("Encrypt", "yes") not in ("yes", "strict") or query.get(
        "TrustServerCertificate", "no"
    ) not in ("yes", "no"):
        raise ValueError("SQL Server 需要加密连接及合法证书配置")
    if not driver or query.get("driver", driver) != driver or any(c in driver for c in "{};\r\n"):
        raise ValueError("SQL Server ODBC 驱动与配置不一致")
    return url.update_query_dict(
        {
            "driver": driver,
            "Encrypt": "yes",
            "TrustServerCertificate": "no",
            "LongAsMax": "yes",
        }
        | {k: v for k, v in query.items() if isinstance(v, str)}
    ).render_as_string(hide_password=False)


def application_engine(
    url: str | URL, *, pool_size: int, overflow: int, recycle: int = 1800, timeout: int = 10
) -> AsyncEngine:
    """每个循环独占有界池。禁用 ODBC 二次池化，断线时物理会话的迁移锁随之释放。"""
    sqlserver = make_url(url).get_backend_name() == "mssql"
    if sqlserver:
        try:
            import pyodbc
        except ImportError:
            raise RuntimeError("SQL Server 需要 unixODBC、pyodbc 和配置的 ODBC 驱动") from None
        pyodbc.pooling = False
    engine = create_async_engine(
        url,
        pool_size=pool_size,
        max_overflow=overflow,
        pool_pre_ping=True,
        pool_recycle=recycle,
        pool_timeout=timeout,
        isolation_level="READ COMMITTED",
        connect_args={"timeout": timeout} if sqlserver else {},
        hide_parameters=True,
        # 通用 String 预绑定为 SQL_VARCHAR 会按字节截断中文，让 pyodbc 使用宽字符绑定。
        **({"use_setinputsizes": False} if sqlserver else {}),
    )
    if sqlserver:
        from agent_platform.bootstrap.sqlserver import PlatformCompiler

        engine.sync_engine.dialect.statement_compiler = PlatformCompiler
    return engine
