"""数据库兼容验收的版本核验；不参与产品权限或连接配置决策。

矩阵入口和真实 fixture 共用此模块。调用方持有并关闭连接、设置 I/O deadline，
本模块只读取服务版本及 Doris 节点状态，不创建库/用户，不读取或输出凭据。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

import asyncmy
from asyncmy.cursors import Cursor
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncConnection


class DatabaseVersionLimits:
    """本次验收范围和元数据预算；平台版本下限不作为外部账号权限门禁。"""

    DORIS_LINES: Final = frozenset({(2, 0), (2, 1), (4, 0), (4, 1)})
    MYSQL_LINES: Final = frozenset({(8, 0), (8, 4)})
    PLATFORM_MYSQL_MINIMUM: Final = (8, 0, 19)
    MAX_CLUSTER_NODES: Final = 64
    CHECK_TIMEOUT_SECONDS: Final = 10
    DORIS_EXPECTED_ENV: Final = "AGENT_PLATFORM_TEST_DORIS_EXPECTED_VERSION"
    MYSQL_EXPECTED_ENV: Final = "AGENT_PLATFORM_TEST_MYSQL_EXPECTED_VERSION"
    RELEASE_PATTERN: Final = re.compile(
        r"(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)(?:[-+][A-Za-z0-9._+-]+)?"
    )
    EXPECTED_PATTERN: Final = re.compile(r"\d+\.\d+(?:\.\d+)?")


class DatabaseVersionError(ValueError):
    """测试目标缺失、版本不符或身份无法证明；错误不含 URL、凭据或元数据原文。"""


@dataclass(frozen=True, kw_only=True)
class DatabaseVersion:
    """已识别的实际服务版本；build 保留构建后缀供脱敏验收报告追溯。"""

    major: int
    minor: int
    patch: int
    build: str

    @property
    def release(self) -> tuple[int, int, int]:
        """返回用于预期匹配及平台最低版本比较的发行版本。"""
        return self.major, self.minor, self.patch


@dataclass(frozen=True, kw_only=True)
class DorisClusterVersion:
    """存活 FE/BE 的实际版本；两侧至少各一节点且发行版本必须一致。"""

    frontends: tuple[DatabaseVersion, ...]
    backends: tuple[DatabaseVersion, ...]


def _parse_release(build: str, *, doris: bool) -> DatabaseVersion:
    value = build.removeprefix("doris-") if doris else build
    match = DatabaseVersionLimits.RELEASE_PATTERN.fullmatch(value)
    if match is None or (not doris and "mariadb" in build.lower()):
        raise DatabaseVersionError("无法识别目标数据库版本或数据库类型不符")
    return DatabaseVersion(
        major=int(match["major"]),
        minor=int(match["minor"]),
        patch=int(match["patch"]),
        build=build,
    )


def _check_expected(version: DatabaseVersion, expected: str | None) -> None:
    if expected is None:
        return
    if DatabaseVersionLimits.EXPECTED_PATTERN.fullmatch(expected) is None:
        raise DatabaseVersionError("预期数据库版本必须为 major.minor 或 major.minor.patch")
    requested = tuple(int(component) for component in expected.split("."))
    if version.release[: len(requested)] != requested:
        raise DatabaseVersionError("实际数据库版本与明确指定的预期版本不符")


def validate_mysql_version(
    build: str,
    expected: str | None = None,
    *,
    require_platform_minimum: bool = False,
) -> DatabaseVersion:
    """核验 MySQL 8.0/8.4，平台目标额外要求 >=8.0.19。

    外部源不使用平台 SDK 下限。expected 可省略，给定时必须是版本线或精确补丁；
    失败抛 DatabaseVersionError，不回显输入原文。
    """
    version = _parse_release(build, doris=False)
    if (version.major, version.minor) not in DatabaseVersionLimits.MYSQL_LINES:
        raise DatabaseVersionError("目标不属于本次 MySQL 8.0/8.4 验收范围")
    if require_platform_minimum and version.release < DatabaseVersionLimits.PLATFORM_MYSQL_MINIMUM:
        raise DatabaseVersionError("平台 MySQL 低于锁版 Agent SDK 要求的 8.0.19")
    _check_expected(version, expected)
    return version


def _live_doris_versions(nodes: Sequence[Mapping[str, object]]) -> tuple[DatabaseVersion, ...]:
    if len(nodes) > DatabaseVersionLimits.MAX_CLUSTER_NODES:
        raise DatabaseVersionError("Doris 测试集群节点数超过元数据预算")
    versions: list[DatabaseVersion] = []
    for node in nodes:
        fields = {name.lower(): value for name, value in node.items()}
        if "alive" not in fields or "version" not in fields:
            raise DatabaseVersionError("Doris 节点元数据缺少 Alive 或 Version")
        if str(fields["alive"]).lower() not in {"true", "1"}:
            continue
        build = fields["version"]
        if not isinstance(build, str):
            raise DatabaseVersionError("Doris 存活节点没有有效构建版本")
        version = _parse_release(build, doris=True)
        if (version.major, version.minor) not in DatabaseVersionLimits.DORIS_LINES:
            raise DatabaseVersionError("目标不属于本次 Doris 2.0/2.1/4.0/4.1 验收范围")
        versions.append(version)
    if not versions:
        raise DatabaseVersionError("Doris FE 或 BE 没有存活且可核验版本的节点")
    return tuple(versions)


def validate_doris_cluster(
    frontends: Sequence[Mapping[str, object]],
    backends: Sequence[Mapping[str, object]],
    expected: str | None = None,
) -> DorisClusterVersion:
    """核验真实 SHOW FRONTENDS/BACKENDS 投影，不使用 MySQL 兼容握手版本。

    测试集群不处于滚动升级中，所有存活节点须具有相同发行补丁版本；构建后缀
    可以不同并完整保留。两侧均要求存活节点；错误不打印节点地址或完整行。
    """
    frontend_versions = _live_doris_versions(frontends)
    backend_versions = _live_doris_versions(backends)
    versions = (*frontend_versions, *backend_versions)
    if len({version.release for version in versions}) != 1:
        raise DatabaseVersionError("Doris 存活 FE/BE 的发行版本不一致")
    for version in versions:
        _check_expected(version, expected)
    return DorisClusterVersion(frontends=frontend_versions, backends=backend_versions)


async def _read_nodes(cursor: Cursor, statement: str) -> tuple[Mapping[str, object], ...]:
    await cursor.execute(statement)
    description = cursor.description
    if description is None:
        raise DatabaseVersionError("Doris 未返回节点元数据，不能证明目标类型")
    columns = tuple(str(column[0]) for column in description)
    rows = await cursor.fetchmany(DatabaseVersionLimits.MAX_CLUSTER_NODES + 1)
    if len(rows) > DatabaseVersionLimits.MAX_CLUSTER_NODES:
        raise DatabaseVersionError("Doris 测试集群节点数超过元数据预算")
    return tuple(dict(zip(columns, row, strict=True)) for row in rows)


async def verify_doris_server(
    connection: asyncmy.Connection, expected: str | None = None
) -> DorisClusterVersion:
    """读取已授权外部 Doris 的 FE/BE 元数据；调用方负责连接预算与关闭。"""
    async with connection.cursor() as cursor:
        frontends = await _read_nodes(cursor, "SHOW FRONTENDS")
        backends = await _read_nodes(cursor, "SHOW BACKENDS")
    return validate_doris_cluster(frontends, backends, expected)


async def verify_mysql_server(
    connection: AsyncConnection,
    expected: str | None = None,
    *,
    require_platform_minimum: bool = False,
) -> DatabaseVersion:
    """通过 SQLAlchemy 表达式读取版本；可用于平台或独立结果目标的只读预检。"""
    build = await connection.scalar(select(func.version()))
    if not isinstance(build, str):
        raise DatabaseVersionError("MySQL 未返回可识别的实际服务器版本")
    return validate_mysql_version(
        build, expected, require_platform_minimum=require_platform_minimum
    )
