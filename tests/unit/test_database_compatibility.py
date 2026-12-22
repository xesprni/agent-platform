"""数据库矩阵的明确目标、版本组装及脱敏报告边界。"""

# ruff: noqa: E402
# 与既有 tools 测试保持一致，仓库工具不进入应用 wheel。
import json
import signal
import subprocess
import sys
from dataclasses import asdict, replace
from pathlib import Path

import pytest
from sqlalchemy.engine import URL

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import database_compatibility as compatibility
from tools.database_compatibility import (
    CompatibilityError,
    CompatibilityOptions,
    CompatibilityStatus,
    CompatibilitySuite,
    DatabaseTarget,
    checked_url,
    execute,
    prepare_environment,
    pytest_groups,
    read_junit,
)
from tools.database_compatibility import (
    TestSummary as Summary,
)
from tools.database_versions import validate_mysql_version


@pytest.fixture
def options(tmp_path: Path) -> CompatibilityOptions:
    return CompatibilityOptions(
        target=DatabaseTarget.MYSQL,
        expected_version="8.0.19",
        database_url_env="EXPLICIT_SOURCE",
        output=tmp_path,
    )


def test_source_url_does_not_fall_back_to_platform(options: CompatibilityOptions) -> None:
    with pytest.raises(CompatibilityError, match="EXPLICIT_SOURCE"):
        prepare_environment(
            options, {"AGENT_PLATFORM_DATABASE_URL": "mysql+asyncmy://root:secret@127.0.0.1:23306/platform"}
        )


@pytest.mark.parametrize(
    "value",
    [
        "not-a-url-secret",
        "mysql+asyncmy://root:secret@remote:3306/source",
        "mysql+asyncmy://root:secret@127.0.0.1/source",
        "mysql+asyncmy://root:secret@127.0.0.1:23306/source?ssl=false",
    ],
)
def test_bad_url_is_rejected_without_echoing_input(value: str) -> None:
    with pytest.raises(CompatibilityError) as failed:
        checked_url({"TEST_URL": value}, "TEST_URL")
    assert "secret" not in str(failed.value) and value not in str(failed.value)


def test_connector_target_and_expected_version_are_explicit(options: CompatibilityOptions) -> None:
    value = "mysql+asyncmy://root:secret@127.0.0.1:23306/source"
    result = prepare_environment(options, {"EXPLICIT_SOURCE": value})
    assert result["AGENT_PLATFORM_TEST_DATABASE_URL"] == value
    assert result["AGENT_PLATFORM_TEST_MYSQL_ADMIN_URL"] == value
    assert result["AGENT_PLATFORM_TEST_MYSQL_EXPECTED_VERSION"] == "8.0.19"
    assert "AGENT_PLATFORM_DATABASE_URL" not in result
    doris = prepare_environment(
        replace(options, target=DatabaseTarget.DORIS, expected_version="2.1"),
        {"EXPLICIT_SOURCE": value},
    )
    assert doris["AGENT_PLATFORM_TEST_DORIS_EXPECTED_VERSION"] == "2.1"
    assert "AGENT_PLATFORM_TEST_MYSQL_ADMIN_URL" not in doris


def test_platform_group_uses_one_database_and_explicit_redis(
    options: CompatibilityOptions,
) -> None:
    options = replace(
        options,
        suites=(CompatibilitySuite.PLATFORM,),
        platform_url_env="PLATFORM",
        redis_url_env="REDIS",
    )
    environment = {
        "EXPLICIT_SOURCE": "mysql+asyncmy://root:secret@127.0.0.1:23306/source",
        "PLATFORM": "mysql+asyncmy://root:secret@127.0.0.1:23306/application",
    }
    with pytest.raises(CompatibilityError, match="REDIS"):
        prepare_environment(options, environment)
    environment["REDIS"] = "redis://127.0.0.1:23379/0"
    projected = prepare_environment(options, environment)
    assert projected["AGENT_PLATFORM_DATABASE_URL"] == environment["PLATFORM"]
    assert projected["AGENT_PLATFORM_REDIS_URL"] == environment["REDIS"]
    assert not any("RESULT" in name for name in projected)


def test_installation_requires_one_explicit_empty_target(
    options: CompatibilityOptions,
) -> None:
    options = replace(options, suites=(CompatibilitySuite.INSTALLATION,))
    environment = {
        "EXPLICIT_SOURCE": "mysql+asyncmy://root:secret@127.0.0.1:23306/source",
        "AGENT_PLATFORM_RUN_SQL_INSTALLATION_TEST": "1",
    }
    with pytest.raises(CompatibilityError, match="AGENT_PLATFORM_SQL_IMPORT_URL"):
        prepare_environment(options, environment)
    environment["AGENT_PLATFORM_SQL_IMPORT_URL"] = "mysql+asyncmy://root:secret@127.0.0.1:23306"
    with pytest.raises(CompatibilityError, match="数据库名"):
        prepare_environment(options, environment)
    environment["AGENT_PLATFORM_SQL_IMPORT_URL"] = "mysql+asyncmy://root:secret@127.0.0.1:23306/fresh_install"
    assert prepare_environment(options, environment)["AGENT_PLATFORM_RUN_SQL_INSTALLATION_TEST"] == "1"
    del environment["AGENT_PLATFORM_RUN_SQL_INSTALLATION_TEST"]
    with pytest.raises(CompatibilityError, match="AGENT_PLATFORM_RUN_SQL_INSTALLATION_TEST"):
        prepare_environment(options, environment)


@pytest.mark.parametrize(
    "target,suite",
    [
        (DatabaseTarget.MYSQL, CompatibilitySuite.FAULTS),
        (DatabaseTarget.DORIS, CompatibilitySuite.INSTALLATION),
    ],
)
def test_unsupported_target_suite_is_rejected_before_run(
    options: CompatibilityOptions, target: DatabaseTarget, suite: CompatibilitySuite
) -> None:
    with pytest.raises(CompatibilityError):
        replace(options, target=target, suites=(suite,)).validate()


def test_each_connector_group_selects_only_its_source(options: CompatibilityOptions) -> None:
    mysql = pytest_groups(options)
    assert mysql[1].arguments[-2:] == ("-k", "not doris")
    doris = pytest_groups(replace(options, target=DatabaseTarget.DORIS))
    assert doris[1].arguments[-2:] == ("-k", "doris")
    assert "test_actual_doris_metadata_binding_limits_and_readonly_account" in doris[0].arguments[0]


def test_junit_skip_failure_and_absent_report_never_pass(tmp_path: Path) -> None:
    path = tmp_path / "junit.xml"
    path.write_text(
        '<testsuites><testsuite><testcase name="ok"/><testcase name="skip"><skipped>secret</skipped></testcase></testsuite></testsuites>'
    )
    summary = read_junit(path, group="selected", exit_code=0)
    assert summary.status == CompatibilityStatus.INCOMPLETE
    assert summary.passed == 1 and summary.skipped == 1
    assert "secret" not in repr(summary)
    path.write_text(
        "<testsuites><testsuite><testcase><failure>mysql://root:secret@host</failure></testcase></testsuite></testsuites>"
    )
    failed = read_junit(path, group="selected", exit_code=1)
    assert failed.status == CompatibilityStatus.FAILED and failed.failed == 1
    assert "secret" not in repr(failed)
    path.unlink()
    assert read_junit(path, group="selected", exit_code=0).status == CompatibilityStatus.FAILED


def test_junit_pass_requires_tests_and_no_timeout(tmp_path: Path) -> None:
    path = tmp_path / "junit.xml"
    path.write_text('<testsuite><testcase name="verified"/></testsuite>')
    assert read_junit(path, group="selected", exit_code=0).status == CompatibilityStatus.PASSED
    assert (
        read_junit(path, group="selected", exit_code=0, timed_out=True).status
        == CompatibilityStatus.FAILED
    )
    path.write_text("<testsuite/>")
    assert read_junit(path, group="selected", exit_code=0).status == CompatibilityStatus.INCOMPLETE


def test_report_contains_version_and_summary_but_no_secret(
    options: CompatibilityOptions, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def probe(*_arguments: object) -> dict[str, object]:
        return {"source": {"major": 8, "minor": 0, "patch": 19, "build": "8.0.19"}}

    def pytest_summary(
        group: compatibility.PytestGroup, _environment: object, _seconds: float
    ) -> Summary:
        return Summary(group=group.name, status=CompatibilityStatus.PASSED, passed=1, exit_code=0)

    monkeypatch.setattr(compatibility, "probe_versions", probe)
    monkeypatch.setattr(compatibility, "run_pytest", pytest_summary)
    path, status = execute(
        options, {"EXPLICIT_SOURCE": "mysql+asyncmy://root:very-secret@127.0.0.1:23306/source"}
    )
    report = path.read_text()
    assert status == CompatibilityStatus.PASSED
    assert "very-secret" not in report and "mysql+asyncmy" not in report
    assert json.loads(report)["actual_versions"]["source"]["patch"] == 19
    assert path.stat().st_mode & 0o777 == 0o600


def test_preflight_error_is_fixed_and_does_not_launch_pytest(
    options: CompatibilityOptions, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def probe(*_arguments: object) -> dict[str, object]:
        raise RuntimeError("mysql+asyncmy://root:private-secret@host/source")

    def no_pytest(*_arguments: object) -> Summary:
        raise AssertionError("预检失败不得启动测试")

    monkeypatch.setattr(compatibility, "probe_versions", probe)
    monkeypatch.setattr(compatibility, "run_pytest", no_pytest)
    path, status = execute(
        options, {"EXPLICIT_SOURCE": "mysql+asyncmy://root:private-secret@127.0.0.1:23306/source"}
    )
    report = path.read_text()
    assert status == CompatibilityStatus.FAILED
    assert "private-secret" not in report
    assert json.loads(report)["error_code"] == "PREFLIGHT_OR_EXECUTION_FAILED"


def test_wrong_target_version_line_is_rejected_before_network(
    options: CompatibilityOptions,
) -> None:
    with pytest.raises(CompatibilityError, match="验收范围"):
        replace(options, target=DatabaseTarget.DORIS).validate()


def test_group_cleanup_kills_surviving_children_after_parent_exits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    signals: list[tuple[int, int]] = []
    monkeypatch.setattr(compatibility.os, "killpg", lambda pid, value: signals.append((pid, value)))
    with subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True) as process:
        process.wait(timeout=5)
        compatibility.stop_process_group(process)
        assert signals == [(process.pid, signal.SIGTERM), (process.pid, signal.SIGKILL)]


def test_doris_sdk_group_requires_explicit_platform_admin(options: CompatibilityOptions) -> None:
    options = replace(
        options,
        target=DatabaseTarget.DORIS,
        expected_version="2.1.11",
        suites=(CompatibilitySuite.PLATFORM,),
        platform_url_env="PLATFORM",
        redis_url_env="REDIS",
    )
    environment = {
        "EXPLICIT_SOURCE": "mysql+asyncmy://root:secret@127.0.0.1:29030",
        "PLATFORM": "mysql+asyncmy://root:secret@127.0.0.1:23306/platform",
        "REDIS": "redis://127.0.0.1:23379/0",
    }
    with pytest.raises(CompatibilityError, match="AGENT_PLATFORM_TEST_MYSQL_ADMIN_URL"):
        prepare_environment(options, environment)
    environment["AGENT_PLATFORM_TEST_MYSQL_ADMIN_URL"] = "mysql+asyncmy://root:secret@127.0.0.1:23306"
    prepared = prepare_environment(options, environment)
    assert prepared["AGENT_PLATFORM_TEST_MYSQL_ADMIN_URL"] == environment["AGENT_PLATFORM_TEST_MYSQL_ADMIN_URL"]
    groups = pytest_groups(options)
    assert [group.name for group in groups] == ["doris-service", "doris-agent"]
    assert groups[1].arguments[-2:] == ("-k", "doris")


@pytest.mark.parametrize("unsupported_installation", [False, True])
def test_installation_rejects_old_application_version_before_pytest(
    options: CompatibilityOptions,
    unsupported_installation: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    options = replace(options, expected_version="8.0", suites=(CompatibilitySuite.INSTALLATION,))
    environment = {
        "EXPLICIT_SOURCE": "mysql+asyncmy://root:secret@127.0.0.1:23306/external_source",
        "AGENT_PLATFORM_RUN_SQL_INSTALLATION_TEST": "1",
        "AGENT_PLATFORM_SQL_IMPORT_URL": "mysql+asyncmy://root:secret@127.0.0.1:23309/application_import",
    }
    probed: list[tuple[str | None, bool]] = []
    launched: list[str] = []

    async def probe(url: URL, expected: str | None, *, platform: bool = False) -> dict[str, object]:
        probed.append((url.database, platform))
        # 外部来源不受 SDK 下限限制，统一应用库必须满足 SDK 要求。
        supported_application = (
            url.database == "application_import" and not unsupported_installation
        )
        build = "8.0.19" if supported_application else "8.0.18"
        return asdict(validate_mysql_version(build, expected, require_platform_minimum=platform))

    def pytest_summary(
        group: compatibility.PytestGroup, _environment: object, _seconds: float
    ) -> Summary:
        launched.append(group.name)
        return Summary(group=group.name, status=CompatibilityStatus.PASSED, passed=1, exit_code=0)

    monkeypatch.setattr(compatibility, "probe_mysql", probe)
    monkeypatch.setattr(compatibility, "run_pytest", pytest_summary)
    path, status = execute(options, environment)
    assert probed == [("external_source", False), ("application_import", True)]
    if unsupported_installation:
        assert status == CompatibilityStatus.FAILED
        assert launched == []
        assert json.loads(path.read_text())["error_code"] == "PREFLIGHT_OR_EXECUTION_FAILED"
        return
    assert status == CompatibilityStatus.PASSED
    assert launched == ["mysql-installation"]


async def test_platform_probe_does_not_probe_separate_result_database(
    options: CompatibilityOptions, monkeypatch: pytest.MonkeyPatch
) -> None:
    options = replace(
        options,
        suites=(CompatibilitySuite.PLATFORM,),
        platform_url_env="PLATFORM",
        redis_url_env="REDIS",
    )
    environment = prepare_environment(
        options,
        {
            "EXPLICIT_SOURCE": "mysql+asyncmy://root:secret@127.0.0.1:23306/source",
            "PLATFORM": "mysql+asyncmy://root:secret@127.0.0.1:23306/application",
            "REDIS": "redis://127.0.0.1:23379/0",
        },
    )
    probed: list[tuple[str | None, bool]] = []

    async def probe(url: URL, expected: str | None, *, platform: bool = False) -> dict[str, object]:
        probed.append((url.database, platform))
        return {"build": expected}

    monkeypatch.setattr(compatibility, "probe_mysql", probe)
    result = await compatibility.probe_versions(options, environment)
    assert probed == [("source", False), ("application", True)]
    assert set(result) == {"source", "platform"}
