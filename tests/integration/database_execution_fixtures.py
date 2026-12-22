"""账号执行专用随机源与平台库；源端初始化之外的业务事实均经 ORM。"""

# ruff: noqa: E402
from __future__ import annotations

import asyncio
import os
import secrets
import sys
from dataclasses import dataclass, field
from pathlib import Path

import asyncmy
import pytest
from pydantic import TypeAdapter
from sqlalchemy.engine import URL, make_url

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_platform.adapters.pools.registry import Credential
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.schema import create_schema
from agent_platform.modules.policies.schemas import (
    ConnectionConfig,
    ConnectionSnapshot,
    DorisMajorVersion,
)
from agent_platform.shared.contracts import ExecutionContext
from tools.database_versions import (
    DatabaseVersionError,
    DatabaseVersionLimits,
    validate_mysql_version,
    verify_doris_server,
)


@dataclass(frozen=True)
class AccountCredentials:
    """测试专属凭据通过依赖注入使用，不进入快照或失败输出。"""

    username: str = field(repr=False)
    password: str = field(repr=False)

    async def resolve(
        self, connection: ConnectionSnapshot, context: ExecutionContext
    ) -> Credential:
        return Credential(
            generation="isolated-test-1", username=self.username, password=self.password
        )


def admin_url(kind: str = "sql") -> URL:
    """仅默认本机显式批准端口，不从平台业务库派生 DDL 目标。"""
    variable = "AGENT_PLATFORM_TEST_DORIS_URL" if kind == "doris" else "AGENT_PLATFORM_TEST_MYSQL_ADMIN_URL"
    configured = os.environ.get(variable)
    if configured is None:
        pytest.skip(f"必须显式配置隔离外部源 {variable}")
    url = make_url(configured)
    assert url.host in {"127.0.0.1", "localhost", "::1"} and url.port is not None
    return url


async def admin_connection(
    kind: str = "sql", *, require_platform_minimum: bool = False
) -> asyncmy.Connection:
    """外部测试源管理连接先核验实际版本，失败不创建或清理随机对象。

    此连接不选择已有平台 schema，原生版本读取只用于外部源管理预检；平台
    矩阵入口使用工具的 SQLAlchemy 表达式版本读取，不复用此原生连接读业务。
    """
    url = admin_url(kind)
    admin = await asyncmy.connect(
        host=url.host,
        port=url.port,
        user=url.username,
        password=url.password or "",
        autocommit=True,
    )
    try:
        async with asyncio.timeout(DatabaseVersionLimits.CHECK_TIMEOUT_SECONDS):
            if kind == "doris":
                await verify_doris_server(
                    admin, os.environ.get(DatabaseVersionLimits.DORIS_EXPECTED_ENV)
                )
            else:
                async with admin.cursor() as cursor:
                    await cursor.execute("SELECT VERSION()")
                    row = await cursor.fetchone()
                if row is None or not isinstance(row[0], str):
                    raise DatabaseVersionError("MySQL 外部测试源没有返回有效版本")
                validate_mysql_version(
                    row[0],
                    os.environ.get(DatabaseVersionLimits.MYSQL_EXPECTED_ENV),
                    require_platform_minimum=require_platform_minimum,
                )
    except BaseException:
        await admin.ensure_closed()
        raise
    return admin


@pytest.fixture
async def account_source(request):
    """yield (固定随机源快照, writer, reader)，清理仅删除本 fixture 的源对象。"""
    kind = getattr(request, "param", "sql")
    url = admin_url(kind)
    admin = await admin_connection(kind)
    expected = os.environ.get(DatabaseVersionLimits.DORIS_EXPECTED_ENV) if kind == "doris" else None
    # admin_connection已比对真实FE/BE与预期，矩阵路径将该主版本固定进真实连接修订。
    doris_version = (
        TypeAdapter(DorisMajorVersion).validate_python(int(expected.partition(".")[0]))
        if expected is not None
        else None
    )
    suffix = secrets.token_hex(6)
    name, writer_name, reader_name = f"exec_test_{suffix}", f"ew_{suffix}", f"er_{suffix}"
    password = secrets.token_hex(24)
    try:
        async with admin.cursor() as cursor:
            await cursor.execute(f"CREATE DATABASE `{name}`")
            for username in (writer_name, reader_name):
                await cursor.execute(f"CREATE USER '{username}' IDENTIFIED BY '{password}'")
            if kind == "sql":
                await cursor.execute(f"GRANT ALL PRIVILEGES ON `{name}`.* TO '{writer_name}'")
                await cursor.execute(f"GRANT SELECT ON `{name}`.* TO '{reader_name}'")
            else:
                await cursor.execute(
                    f"GRANT SELECT_PRIV,LOAD_PRIV,CREATE_PRIV,ALTER_PRIV,DROP_PRIV ON `{name}`.* TO '{writer_name}'"
                )
                await cursor.execute(f"GRANT SELECT_PRIV ON `{name}`.* TO '{reader_name}'")
        source = ConnectionSnapshot(
            id=f"exec-{suffix}",
            revision=1,
            kind=kind,
            config=ConnectionConfig(
                host=url.host,
                port=url.port,
                database=name,
                tls=False,
                pool_size=1,
                max_overflow=0,
                pool_pre_ping=False,
                **({"doris_version": doris_version} if doris_version is not None else {}),
            ),
        )
        yield (
            source,
            AccountCredentials(writer_name, password),
            AccountCredentials(reader_name, password),
        )
    finally:
        async with admin.cursor() as cursor:
            for username in (writer_name, reader_name):
                await cursor.execute(f"DROP USER IF EXISTS '{username}'")
            await cursor.execute(f"DROP DATABASE IF EXISTS `{name}`")
        await admin.ensure_closed()


@pytest.fixture
async def execution_database():
    """随机单库测试 schema 直接由当前 ORM 初始化，不修改共享库。"""
    admin = await admin_connection(require_platform_minimum=True)
    schema = f"exec_platform_{secrets.token_hex(6)}"
    url = admin_url().set(database=schema)
    database = None
    try:
        async with admin.cursor() as cursor:
            await cursor.execute(f"CREATE DATABASE `{schema}`")
        settings = Settings(database_url=url.render_as_string(hide_password=False))
        database = Database(settings)
        async with asyncio.timeout(60):
            async with database.engine.begin() as connection:
                await connection.run_sync(create_schema)
        yield database, settings
    finally:
        if database is not None:
            await database.close()
        async with admin.cursor() as cursor:
            await cursor.execute(f"DROP DATABASE IF EXISTS `{schema}`")
        await admin.ensure_closed()
