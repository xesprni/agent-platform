"""组合容器实际启动配置、无期限审批、分批搜索和配额兼容性。"""

import asyncio
import os
import sys
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from supervisor.options import ServerOptions

from agent_platform.entrypoints import apollo_start, container_start
from agent_platform.entrypoints.runtime_health import CombinedRuntimeEnv
from agent_platform.modules.runs.models import RunStatus
from agent_platform.modules.workflows.execution import _ChildPolling
from agent_platform.shared.contracts import DomainError


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({}, {"control": 1, "rule": 2, "agent": 2}),
        ({"CONCURRENCY": "3"}, {"control": 1, "rule": 3, "agent": 3}),
        (
            {"CONCURRENCY": "4", "AGENT_CONCURRENCY": "5", "CONTROL_CONCURRENCY": "2"},
            {"control": 2, "rule": 4, "agent": 5},
        ),
    ],
)
def test_image_command_isolates_queues(monkeypatch, overrides, expected):
    """沿 Dockerfile 的入口链渲染实际配置，不启动外部进程。"""
    environment = {f"AGENT_PLATFORM_WORKER_{key}": value for key, value in overrides.items()}
    commands = {}

    def capture_supervisor(arguments):
        options = ServerOptions()
        options.realize(arguments)
        for group in options.process_group_configs:
            for process in group.process_configs:
                if process.name.startswith("worker") and process.autostart:
                    commands[process.name] = process.command.split()

    def execute(program, command, merged):
        assert program == "python" and command[1:] == ["-m", CombinedRuntimeEnv.CONTAINER_MODULE]
        with patch.dict(os.environ, merged, clear=True):
            assert container_start.main() == 0
        raise SystemExit(0)

    monkeypatch.setattr(container_start.supervisord, "main", capture_supervisor)
    monkeypatch.setattr(os, "execvpe", execute)
    monkeypatch.setattr(
        sys, "argv", ["apollo_start", "python", "-m", CombinedRuntimeEnv.CONTAINER_MODULE]
    )
    with patch.dict(os.environ, environment, clear=True), pytest.raises(SystemExit) as exited:
        apollo_start.main()
    assert exited.value.code == 0
    assert set(commands) == {f"worker_{queue}" for queue in expected}
    for queue, concurrency in expected.items():
        args = commands[f"worker_{queue}"]
        assert args[args.index("-Q") + 1] == queue
        assert f"--concurrency={concurrency}" in args


def test_direct_legacy_entrypoint_warns(monkeypatch, capsys):
    with patch.dict(os.environ, {"AGENT_PLATFORM_WORKER_CONCURRENCY": "3"}, clear=True):
        monkeypatch.setattr(container_start.supervisord, "main", lambda arguments: None)
        assert container_start.main() == 0
        assert os.environ["AGENT_PLATFORM_COMBINED_LEGACY_WORKER"] == "true"
        assert "混合 Worker" in capsys.readouterr().err


async def test_approval_without_parent_deadline_is_bounded_and_cancellable(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)
    polling = _ChildPolling(deadline=None, approval_wait_seconds=60)
    for _ in range(5):
        await polling.wait(RunStatus.WAITING_APPROVAL)
    assert [call.args[0] for call in sleep.await_args_list] == [2, 4, 8, 15, 15]
    polling._approval_until = asyncio.get_running_loop().time() - 1
    with pytest.raises(DomainError) as timeout:
        await polling.wait(RunStatus.WAITING_APPROVAL)
    assert timeout.value.code == "WORKFLOW_APPROVAL_TIMEOUT"
    await polling.wait(RunStatus.RUNNING)
    await polling.wait(RunStatus.WAITING_APPROVAL)
    sleep.assert_awaited_with(2)
    sleep.side_effect = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await polling.wait(RunStatus.WAITING_APPROVAL)
    expired = _ChildPolling(
        deadline=datetime.now(UTC) - timedelta(seconds=1), approval_wait_seconds=60
    )
    with pytest.raises(DomainError) as deadline:
        await expired.wait(RunStatus.WAITING_APPROVAL)
    assert deadline.value.code == "DEADLINE_EXCEEDED"
