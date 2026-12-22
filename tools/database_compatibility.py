"""显式本机数据库版本验收入口：复用 pytest，只保存脱敏计数和真实构建。

用法见 deploy/README.compatibility.md。工具不创建数据库、不运行 Docker，
不读取 .env 推导目标。每次运行有总 deadline，pytest 子进程组在取消/超时后终止；
临时 JUnit 置于私有目录且不复制错误正文，跳过不会被计为兼容通过。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ElementTree
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Final
from uuid import uuid4

import asyncmy
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from tools.database_versions import DatabaseVersionLimits, verify_doris_server, verify_mysql_server

ROOT: Final = Path(__file__).resolve().parents[1]


class CompatibilityLimits:
    """验收工具自身的时间、文件和连接边界，单位见名称。"""

    DEFAULT_SECONDS: Final = 1800
    MAX_SECONDS: Final = 3600
    CONNECT_SECONDS: Final = 5
    PROBE_SECONDS: Final = 15
    CLEANUP_SECONDS: Final = 5
    MAX_JUNIT_BYTES: Final = 8 * 1024 * 1024
    LOOPBACK: Final = frozenset({"127.0.0.1", "localhost", "::1"})
    INSTALLATION_VARIABLES: Final = ("AGENT_PLATFORM_SQL_IMPORT_URL",)


class DatabaseTarget(StrEnum):
    """本轮验收的来源类型；平台始终使用 MySQL。"""

    MYSQL = "mysql"
    DORIS = "doris"


class CompatibilitySuite(StrEnum):
    """可独立运行的测试组，不把未选择的测试组宣称为已通过。"""

    CONNECTORS = "connectors"
    PLATFORM = "platform"
    INSTALLATION = "installation"
    FAULTS = "faults"


class CompatibilityStatus(StrEnum):
    """通过、失败和未完成分开表达。"""

    PASSED = "passed"
    FAILED = "failed"
    INCOMPLETE = "incomplete"


class CompatibilityError(ValueError):
    """只携带固定脱敏消息，禁止包含连接 URL 或驱动原文。"""


@dataclass(frozen=True, kw_only=True)
class CompatibilityOptions:
    """一次明确版本的验收；字段只保存环境变量名，不保存秘密。"""

    target: DatabaseTarget
    expected_version: str
    database_url_env: str
    output: Path
    suites: tuple[CompatibilitySuite, ...] = (CompatibilitySuite.CONNECTORS,)
    platform_url_env: str | None = None
    redis_url_env: str | None = None
    timeout_seconds: int = CompatibilityLimits.DEFAULT_SECONDS

    def validate(self) -> None:
        """在任何网络和文件副作用前拒绝不支持的版本参数和测试组合。"""
        if DatabaseVersionLimits.EXPECTED_PATTERN.fullmatch(self.expected_version) is None:
            raise CompatibilityError("预期版本必须为 major.minor 或 major.minor.patch")
        line = tuple(int(part) for part in self.expected_version.split(".")[:2])
        supported = (
            DatabaseVersionLimits.MYSQL_LINES
            if self.target == DatabaseTarget.MYSQL
            else DatabaseVersionLimits.DORIS_LINES
        )
        if line not in supported:
            raise CompatibilityError("预期版本不属于本次目标数据库的验收范围")
        if not 1 <= self.timeout_seconds <= CompatibilityLimits.MAX_SECONDS:
            raise CompatibilityError("总 deadline 必须为 1 至 3600 秒")
        if not self.suites or len(set(self.suites)) != len(self.suites):
            raise CompatibilityError("测试组不能为空或重复")
        if self.target == DatabaseTarget.DORIS and CompatibilitySuite.INSTALLATION in self.suites:
            raise CompatibilityError("Doris 不运行平台 MySQL 空库安装组")
        if self.target == DatabaseTarget.MYSQL and CompatibilitySuite.FAULTS in self.suites:
            raise CompatibilityError("faults 组当前专用于 Doris 协议故障测试")


@dataclass(frozen=True, kw_only=True)
class PytestGroup:
    """一个固定测试调用；只允许由工具中的已知用例目录装配。"""

    name: str
    arguments: tuple[str, ...]


@dataclass(frozen=True, kw_only=True)
class TestSummary:
    """JUnit 的无正文投影；超时、失败或跳过均不能返回 passed。"""

    group: str
    status: CompatibilityStatus
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    exit_code: int | None = None
    timed_out: bool = False


def checked_url(environment: Mapping[str, str], variable: str, *, redis: bool = False) -> URL:
    """只接受显式本机端口，数据库传输固定 asyncmy；错误不显示原输入。"""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", variable):
        raise CompatibilityError("URL 环境变量名称无效")
    value = environment.get(variable)
    if not value:
        raise CompatibilityError(f"必须显式设置环境变量 {variable}")
    try:
        url = make_url(value)
    except Exception:
        raise CompatibilityError("测试地址格式无效") from None
    if (
        url.drivername != ("redis" if redis else "mysql+asyncmy")
        or url.host not in CompatibilityLimits.LOOPBACK
        or url.port is None
        or not 1 <= url.port <= 65535
        or url.query
        or (not redis and not url.username)
    ):
        raise CompatibilityError("仅允许显式本机端口、无额外选项的测试地址")
    return url


def prepare_environment(
    options: CompatibilityOptions, supplied: Mapping[str, str]
) -> dict[str, str]:
    """投影显式目标；应用与结果使用同一库，不从应用 URL 推导外部源或安装目标。"""
    options.validate()
    environment = dict(supplied)
    checked_url(environment, options.database_url_env)
    primary = environment[options.database_url_env]
    if options.target == DatabaseTarget.MYSQL:
        environment["AGENT_PLATFORM_TEST_DATABASE_URL"] = primary
        environment["AGENT_PLATFORM_TEST_MYSQL_ADMIN_URL"] = primary
        environment["AGENT_PLATFORM_TEST_MYSQL_EXPECTED_VERSION"] = options.expected_version
    else:
        environment["AGENT_PLATFORM_TEST_DORIS_URL"] = primary
        environment["AGENT_PLATFORM_TEST_DORIS_EXPECTED_VERSION"] = options.expected_version
    if CompatibilitySuite.PLATFORM in options.suites:
        if options.platform_url_env is None or options.redis_url_env is None:
            raise CompatibilityError("platform 组需要明确 platform 与 Redis URL 环境变量")
        platform = checked_url(environment, options.platform_url_env)
        if not platform.database:
            raise CompatibilityError("平台测试地址必须明确数据库名")
        checked_url(environment, options.redis_url_env, redis=True)
        environment["AGENT_PLATFORM_DATABASE_URL"] = environment[options.platform_url_env]
        environment["AGENT_PLATFORM_REDIS_URL"] = environment[options.redis_url_env]
        if options.target == DatabaseTarget.DORIS:
            # SDK 链路创建自己的随机平台库，管理员目标必须另外明确给出。
            checked_url(environment, "AGENT_PLATFORM_TEST_MYSQL_ADMIN_URL")
    if CompatibilitySuite.INSTALLATION in options.suites:
        urls = [
            checked_url(environment, name) for name in CompatibilityLimits.INSTALLATION_VARIABLES
        ]
        if any(not url.database for url in urls):
            raise CompatibilityError("安装组需要明确数据库名的全新空库目标")
        if environment.get("AGENT_PLATFORM_RUN_SQL_INSTALLATION_TEST") != "1":
            raise CompatibilityError("安装组必须显式设置 AGENT_PLATFORM_RUN_SQL_INSTALLATION_TEST=1")
    return environment


def pytest_groups(options: CompatibilityOptions) -> tuple[PytestGroup, ...]:
    """复用现有测试，只选择本目标类型，避免另一参数源缺配置造成假通过。"""
    result: list[PytestGroup] = []
    for suite in options.suites:
        if suite == CompatibilitySuite.CONNECTORS:
            if options.target == DatabaseTarget.DORIS:
                result.append(
                    PytestGroup(
                        name="doris-metadata",
                        arguments=(
                            "tests/integration/test_doris_connector.py::test_actual_doris_metadata_binding_limits_and_readonly_account",
                        ),
                    )
                )
                selection = "doris"
            else:
                result.append(
                    PytestGroup(
                        name="mysql-connector",
                        arguments=("tests/integration/test_sql_connector.py",),
                    )
                )
                selection = "not doris"
            result.append(
                PytestGroup(
                    name="account-execution",
                    arguments=(
                        "tests/integration/test_database_account_execution.py",
                        "-k",
                        selection,
                    ),
                )
            )
        elif suite == CompatibilitySuite.PLATFORM:
            if options.target == DatabaseTarget.DORIS:
                result.append(
                    PytestGroup(
                        name="doris-service",
                        arguments=(
                            "tests/integration/test_doris_connector.py::test_actual_doris_service_live_grant_and_persisted_evidence",
                        ),
                    )
                )
                result.append(
                    PytestGroup(
                        name="doris-agent",
                        arguments=("tests/integration/test_agent_database_chain.py", "-k", "doris"),
                    )
                )
            else:
                result.append(
                    PytestGroup(
                        name="mysql-platform",
                        arguments=(
                            "tests/integration/test_agent_persistence.py",
                            "tests/integration/test_schema_identity.py",
                            "tests/integration/test_database_execution_receipts.py",
                        ),
                    )
                )
                result.append(
                    PytestGroup(
                        name="mysql-result",
                        arguments=(
                            "tests/integration/test_result_delivery.py::test_real_mysql_redis_intent_mapping_isolated_and_retry_receipt",
                        ),
                    )
                )
        elif suite == CompatibilitySuite.INSTALLATION:
            result.append(
                PytestGroup(
                    name="mysql-installation",
                    arguments=(
                        "tests/integration/test_schema_sql_installation.py::test_sql_installation_schema_and_reentrant_initialization",
                    ),
                )
            )
        elif suite == CompatibilitySuite.FAULTS:
            result.append(
                PytestGroup(
                    name="doris-faults",
                    arguments=("tests/integration/test_doris_driver_faults.py",),
                )
            )
    return tuple(result)


def read_junit(
    path: Path, *, group: str, exit_code: int | None, timed_out: bool = False
) -> TestSummary:
    """只读取有界 JUnit 计数，不复制可能含 SQL、参数或秘密的错误正文。"""
    counts = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0}
    if path.is_file() and path.stat().st_size <= CompatibilityLimits.MAX_JUNIT_BYTES:
        try:
            root = ElementTree.parse(path).getroot()
            for case in root.iter("testcase"):
                if case.find("error") is not None:
                    counts["errors"] += 1
                elif case.find("failure") is not None:
                    counts["failed"] += 1
                elif case.find("skipped") is not None:
                    counts["skipped"] += 1
                else:
                    counts["passed"] += 1
        except (ElementTree.ParseError, OSError):
            counts["errors"] += 1
    else:
        counts["errors"] += 1
    status = CompatibilityStatus.PASSED
    if timed_out or exit_code != 0 or counts["failed"] or counts["errors"]:
        status = CompatibilityStatus.FAILED
    elif counts["skipped"] or not counts["passed"]:
        status = CompatibilityStatus.INCOMPLETE
    return TestSummary(
        group=group, status=status, exit_code=exit_code, timed_out=timed_out, **counts
    )


def stop_process_group(process: subprocess.Popen[bytes]) -> None:
    """只终止本工具建立的子进程组，避免超时后初始化子进程继续运行。"""
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=CompatibilityLimits.CLEANUP_SECONDS)
    except subprocess.TimeoutExpired:
        pass
    # 父 pytest 已退出不代表忽略 SIGTERM 的初始化子进程也已退出。
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait(timeout=CompatibilityLimits.CLEANUP_SECONDS)


def run_pytest(group: PytestGroup, environment: Mapping[str, str], seconds: float) -> TestSummary:
    """静默运行固定用例，JUnit 私有临时文件在投影后销毁。"""
    with tempfile.TemporaryDirectory(prefix="ap-database-compat-") as temporary:
        report = Path(temporary) / "junit.xml"
        command = [
            sys.executable,
            "-m",
            "pytest",
            *group.arguments,
            "-q",
            "--tb=no",
            "--junitxml",
            str(report),
        ]
        with subprocess.Popen(
            command,
            cwd=ROOT,
            env=dict(environment),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        ) as process:
            timed_out = False
            try:
                exit_code = process.wait(timeout=max(0.01, seconds))
            except subprocess.TimeoutExpired:
                timed_out = True
                stop_process_group(process)
                exit_code = process.returncode
            except BaseException:
                stop_process_group(process)
                raise
        return read_junit(report, group=group.name, exit_code=exit_code, timed_out=timed_out)


async def probe_mysql(
    url: URL, expected: str | None, *, platform: bool = False
) -> dict[str, object]:
    """通过表达式核对 MySQL 和 SDK 下限，不读取业务表。"""
    engine = create_async_engine(
        url,
        poolclass=NullPool,
        hide_parameters=True,
        connect_args={"connect_timeout": CompatibilityLimits.CONNECT_SECONDS},
    )
    try:
        async with asyncio.timeout(CompatibilityLimits.PROBE_SECONDS):
            async with engine.connect() as connection:
                return asdict(
                    await verify_mysql_server(
                        connection, expected, require_platform_minimum=platform
                    )
                )
    finally:
        await engine.dispose()


async def probe_doris(url: URL, expected: str) -> dict[str, object]:
    """核对真实 FE/BE 构建，连接始终由本次探测关闭。"""
    async with asyncio.timeout(CompatibilityLimits.PROBE_SECONDS):
        connection = await asyncmy.connect(
            host=url.host,
            port=url.port,
            user=url.username,
            password=url.password or "",
            autocommit=True,
            connect_timeout=CompatibilityLimits.CONNECT_SECONDS,
        )
        try:
            return asdict(await verify_doris_server(connection, expected))
        finally:
            connection.close()


async def probe_versions(
    options: CompatibilityOptions, environment: Mapping[str, str]
) -> dict[str, object]:
    """核对实际版本；统一应用库与安装目标均验证 SDK 下限。"""
    primary = checked_url(environment, options.database_url_env)
    if options.target == DatabaseTarget.DORIS:
        result: dict[str, object] = {"source": await probe_doris(primary, options.expected_version)}
    else:
        result = {"source": await probe_mysql(primary, options.expected_version)}
    if CompatibilitySuite.PLATFORM in options.suites:
        expected = options.expected_version if options.target == DatabaseTarget.MYSQL else None
        result["platform"] = await probe_mysql(
            checked_url(environment, "AGENT_PLATFORM_DATABASE_URL"), expected, platform=True
        )
        if options.target == DatabaseTarget.DORIS:
            result["platform_admin"] = await probe_mysql(
                checked_url(environment, "AGENT_PLATFORM_TEST_MYSQL_ADMIN_URL"), None, platform=True
            )
    if CompatibilitySuite.INSTALLATION in options.suites:
        for name in CompatibilityLimits.INSTALLATION_VARIABLES:
            result[name] = await probe_mysql(
                checked_url(environment, name),
                options.expected_version,
                platform=True,
            )
    return result


def execute(
    options: CompatibilityOptions, supplied: Mapping[str, str]
) -> tuple[Path, CompatibilityStatus]:
    """按总 deadline 串行运行，不因部分测试通过而忽略跳过或预检失败。"""
    environment = prepare_environment(options, supplied)
    started = datetime.now(UTC)
    directory = (
        options.output
        / f"{options.target}-{options.expected_version}-{started.strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:6]}"
    )
    directory.mkdir(parents=True, mode=0o700)
    deadline = time.monotonic() + options.timeout_seconds
    report: dict[str, object] = {
        "target": options.target.value,
        "expected_version": options.expected_version,
        "started_at": started.isoformat(),
        "selected_suites": [suite.value for suite in options.suites],
    }
    summaries: list[TestSummary] = []
    try:
        report["actual_versions"] = asyncio.run(
            asyncio.wait_for(probe_versions(options, environment), timeout=options.timeout_seconds)
        )
        for group in pytest_groups(options):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                summaries.append(
                    TestSummary(
                        group=group.name, status=CompatibilityStatus.INCOMPLETE, timed_out=True
                    )
                )
                break
            summaries.append(run_pytest(group, environment, remaining))
    except KeyboardInterrupt:
        report["error_code"] = "INTERRUPTED"
    except Exception:
        # 驱动和 pytest 原始异常可能包含秘密，公开证据只记录固定阶段码。
        report["error_code"] = "PREFLIGHT_OR_EXECUTION_FAILED"
    if report.get("error_code") or any(
        item.status == CompatibilityStatus.FAILED for item in summaries
    ):
        status = CompatibilityStatus.FAILED
    elif (
        not summaries
        or any(item.status != CompatibilityStatus.PASSED for item in summaries)
        or len(summaries) != len(pytest_groups(options))
    ):
        status = CompatibilityStatus.INCOMPLETE
    else:
        status = CompatibilityStatus.PASSED
    report.update(
        status=status.value,
        finished_at=datetime.now(UTC).isoformat(),
        tests=[asdict(item) for item in summaries],
    )
    path = directory / "report.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    path.chmod(0o600)
    return path, status


def main(arguments: Sequence[str] | None = None) -> None:
    """所有数据库由明确环境提供，命令行及公开输出只显示非秘密参数。"""
    parser = argparse.ArgumentParser(description="显式本机 Doris/MySQL 版本兼容验证；跳过不算通过")
    parser.add_argument("--target", choices=DatabaseTarget, required=True)
    parser.add_argument("--expected-version", required=True)
    parser.add_argument("--database-url-env", required=True)
    parser.add_argument("--platform-url-env")
    parser.add_argument("--redis-url-env")
    parser.add_argument("--suite", choices=CompatibilitySuite, action="append")
    parser.add_argument(
        "--output", type=Path, default=ROOT / "artifacts" / "database-compatibility"
    )
    parser.add_argument("--timeout-seconds", type=int, default=CompatibilityLimits.DEFAULT_SECONDS)
    parsed = parser.parse_args(arguments)
    options = CompatibilityOptions(
        target=DatabaseTarget(parsed.target),
        expected_version=parsed.expected_version,
        database_url_env=parsed.database_url_env,
        output=parsed.output,
        suites=tuple(
            CompatibilitySuite(item) for item in (parsed.suite or [CompatibilitySuite.CONNECTORS])
        ),
        platform_url_env=parsed.platform_url_env,
        redis_url_env=parsed.redis_url_env,
        timeout_seconds=parsed.timeout_seconds,
    )
    try:
        path, status = execute(options, os.environ)
    except CompatibilityError as error:
        parser.error(str(error))
    print(json.dumps({"report": str(path), "status": status.value}, ensure_ascii=False))
    raise SystemExit(0 if status == CompatibilityStatus.PASSED else 1)


if __name__ == "__main__":
    main()
