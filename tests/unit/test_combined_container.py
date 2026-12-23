"""通过真实 Supervisor 和无网络的角色替身检验单容器启停、重启及退出码。"""

import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TypedDict

import pytest
from pydantic import ValidationError

from agent_platform.entrypoints.container_start import ContainerOptions, SupervisorFiles
from agent_platform.entrypoints.runtime_health import CombinedRuntimeEnv

ROLE_PROBE = """
import json, os, signal, sys, time
from pathlib import Path

role = sys.argv[4] if sys.argv[1] == 'celery' else sys.argv[1]
root = Path(os.environ['TEST_ROLE_DIR'])
if os.environ.get('TEST_BROKEN_ROLE') == role:
    sys.exit(1)
def finish(signum, frame):
    (root / (role + '.stopped')).touch()
    sys.exit(0)
signal.signal(signal.SIGTERM, finish)
record = {
    'pid': os.getpid(), 'args': sys.argv[2:],
    'directory': os.environ['AGENT_PLATFORM_COMBINED_RUNTIME_DIR'],
    'generation': os.environ['AGENT_PLATFORM_COMBINED_GENERATION'],
    'ingress': os.environ['AGENT_PLATFORM_KAFKA_INGRESS_ENABLED'],
    'delivery': os.environ['AGENT_PLATFORM_DELIVERY_ENABLED'],
}
path = root / (role + '.starting')
path.write_text(json.dumps(record))
path.replace(root / role)
if role in ('kafka_ingress', 'result_delivery'):
    import asyncio
    from agent_platform.entrypoints.async_role import run_role
    from agent_platform.entrypoints.runtime_health import Role
    async def serve():
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            (root / (role + '.drained')).touch()
    asyncio.run(run_role(Role(role), serve))
else:
    while True:
        time.sleep(60)
"""

PYTHON_WRAPPER = """#!/bin/sh
case "$2" in
  agent_platform.entrypoints.kafka_triggers)
    exec "$TEST_PYTHON" "$TEST_SCRIPT" kafka_ingress "$@" ;;
  agent_platform.entrypoints.result_delivery)
    exec "$TEST_PYTHON" "$TEST_SCRIPT" result_delivery "$@" ;;
  agent_platform.entrypoints.container_start)
    exec "$TEST_PYTHON" "$@" ;;
  *) exit 2 ;;
esac
"""


class RoleRecord(TypedDict):
    """测试进程报告的实际启动代数、操作系统 PID 和角色参数。"""

    args: list[str]
    pid: int
    directory: str
    generation: str
    ingress: str
    delivery: str


@contextmanager
def running_container(
    directory: Path, *, broken_role: str = "", disabled: str | None = None
) -> Iterator[subprocess.Popen[bytes]]:
    """使用真实镜像默认命令，替换外部 I/O 角色，失败时也收回全部子进程。"""
    script = directory / "role.py"
    script.write_text(ROLE_PROBE)
    for executable, role in [("uvicorn", "api"), ("celery", "celery")]:
        wrapper = directory / executable
        wrapper.write_text(f'#!/bin/sh\nexec "$TEST_PYTHON" "$TEST_SCRIPT" {role} "$@"\n')
        wrapper.chmod(0o700)
    # 保留真实的 FATAL 监听器和异步生命周期，替换会连接外部服务的业务协程。
    python = directory / "python"
    python.write_text(PYTHON_WRAPPER)
    python.chmod(0o700)
    environment = {
        **os.environ,
        "PATH": os.pathsep.join(
            [str(directory), str(Path(sys.executable).parent), os.environ["PATH"]]
        ),
        "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src"),
        "AGENT_PLATFORM_API_PORT": "8123",
        "AGENT_PLATFORM_WORKER_CONCURRENCY": "3",
        "AGENT_PLATFORM_CONTAINER_STOP_SECONDS": "2",
        "TEST_ROLE_DIR": str(directory),
        "TEST_PYTHON": sys.executable,
        "TEST_SCRIPT": str(script),
        "TEST_BROKEN_ROLE": broken_role,
    }
    for key in (CombinedRuntimeEnv.KAFKA_INGRESS, CombinedRuntimeEnv.RESULT_DELIVERY):
        environment.pop(key, None)
    if disabled:
        environment[disabled] = "off"
    # 部分本机沙箱不能重开 /dev/stdout。只将容器日志设备替换为测试目录中的普通文件。
    config = directory / "supervisord.conf"
    config.write_text(
        SupervisorFiles.CONFIG.read_text()
        .replace("/dev/stdout", str(directory / "stdout.log"))
        .replace("/dev/stderr", str(directory / "stderr.log"))
    )
    start = (
        "import sys; from pathlib import Path; "
        "from agent_platform.entrypoints import container_start as startup; "
        "from unittest.mock import AsyncMock; "
        "startup.prepare_database = AsyncMock(); "
        "from agent_platform.entrypoints.container_start import SupervisorFiles, main; "
        "SupervisorFiles.CONFIG = Path(sys.argv[1]); sys.exit(main())"
    )
    with (directory / "supervisor.log").open("wb") as stdout:
        process = subprocess.Popen(
            [sys.executable, "-c", start, str(config)],
            env=environment,
            stdout=stdout,
            stderr=subprocess.STDOUT,
        )
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=12)


def role_record(directory: Path, role: str, previous_pid: int | None = None) -> RoleRecord:
    """在有界时间内等到角色首次启动或恢复；原子替换防止读取半份证据。"""
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        path = directory / role
        if path.exists():
            record: RoleRecord = json.loads(path.read_text())
            if record["pid"] != previous_pid:
                return record
        time.sleep(0.05)
    pytest.fail((directory / "supervisor.log").read_text())


def test_runtime_starts_and_recovers_roles_then_drains_on_term(tmp_path: Path) -> None:
    """同一代数传给五个角色，异常退出独立恢复，TERM 允许两个异步服务清理。"""
    with running_container(tmp_path) as process:
        api = role_record(tmp_path, "api")
        worker = role_record(tmp_path, "worker")
        beat = role_record(tmp_path, "beat")
        ingress = role_record(tmp_path, "kafka_ingress")
        delivery = role_record(tmp_path, "result_delivery")
        assert "8123" in api["args"]
        assert "--concurrency=3" in worker["args"]
        assert f"--hostname=worker-{worker['generation']}@%h" in worker["args"]
        assert "rule,agent,control" in worker["args"]
        assert ingress["args"] == ["-m", "agent_platform.entrypoints.kafka_triggers"]
        assert delivery["args"] == ["-m", "agent_platform.entrypoints.result_delivery"]
        for record in (worker, beat, ingress, delivery):
            assert record["generation"] == api["generation"]
            assert record["directory"] == api["directory"]
            assert record["ingress"] == record["delivery"] == "true"
        for record in (beat, ingress, delivery):
            os.kill(record["pid"], signal.SIGKILL)
        role_record(tmp_path, "beat", previous_pid=beat["pid"])
        for role, record in (("kafka_ingress", ingress), ("result_delivery", delivery)):
            restarted = role_record(tmp_path, role, previous_pid=record["pid"])
            wait_for_heartbeat(restarted, role)
        process.terminate()
        assert process.wait(timeout=12) == 0
    assert all((tmp_path / (name + ".stopped")).exists() for name in ("api", "worker", "beat"))
    assert (tmp_path / "kafka_ingress.drained").exists()
    assert (tmp_path / "result_delivery.drained").exists()
    assert not Path(api["directory"]).exists()


def wait_for_heartbeat(record: RoleRecord, role: str) -> None:
    """确认是本次启动的进程已经开始报活，避免在 TERM 处理器安装前终止进程。"""
    path = Path(record["directory"]) / f"{role}.json"
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if path.exists():
            heartbeat = json.loads(path.read_text())
            if heartbeat["pid"] == record["pid"] and heartbeat["phase"] == "active":
                return
        time.sleep(0.05)
    pytest.fail(f"{role} 没有活动心跳")


@pytest.mark.parametrize(
    ("key", "disabled", "remaining"),
    [
        ("AGENT_PLATFORM_KAFKA_INGRESS_ENABLED", "kafka_ingress", "result_delivery"),
        ("AGENT_PLATFORM_DELIVERY_ENABLED", "result_delivery", "kafka_ingress"),
    ],
)
def test_disabled_role_is_not_spawned(
    tmp_path: Path, key: str, disabled: str, remaining: str
) -> None:
    """显式关闭只影响指定角色，不能因独立命令拒绝启动而拖垮整个容器。"""
    with running_container(tmp_path, disabled=key):
        wait_for_heartbeat(role_record(tmp_path, remaining), remaining)
    assert not (tmp_path / disabled).exists()
    assert (tmp_path / f"{remaining}.drained").exists()


@pytest.mark.parametrize("broken_role", ["worker", "kafka_ingress", "result_delivery"])
def test_permanent_role_failure_drains_others_and_exits_nonzero(
    tmp_path: Path, broken_role: str
) -> None:
    """永久启动失败后 API 和其他角色同样停止，允许 on-failure 策略重启容器。"""
    with running_container(tmp_path, broken_role=broken_role) as process:
        role_record(tmp_path, "api")
        assert process.wait(timeout=25) == 1
    assert (tmp_path / "api.stopped").exists()
    assert (tmp_path / "beat.stopped").exists()


def test_options_dont_enable_combined_health_for_explicit_single_role(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """只导入组合配置不会留下组合探针标记；独立 Uvicorn/Celery 的环境不受影响。"""
    for key in (CombinedRuntimeEnv.DIRECTORY, CombinedRuntimeEnv.GENERATION):
        monkeypatch.delenv(key, raising=False)
    ContainerOptions()
    assert CombinedRuntimeEnv.GENERATION not in os.environ


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("AGENT_PLATFORM_WORKER_CONCURRENCY", "0"),
        ("AGENT_PLATFORM_WORKER_CONCURRENCY", "65"),
        ("AGENT_PLATFORM_CONTAINER_STOP_SECONDS", "0"),
        ("AGENT_PLATFORM_CONTAINER_STOP_SECONDS", "3601"),
        ("AGENT_PLATFORM_API_PORT", "65536"),
        ("AGENT_PLATFORM_KAFKA_INGRESS_ENABLED", "invalid"),
        ("AGENT_PLATFORM_DELIVERY_ENABLED", "invalid"),
    ],
)
def test_container_rejects_invalid_resource_budgets(
    key: str, value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """无效端口、过多子进程或无界排空在复制进程前被拒绝。"""
    monkeypatch.setenv(key, value)
    with pytest.raises(ValidationError):
        ContainerOptions()
