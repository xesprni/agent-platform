"""异步日志的压力、退出、指标分流、文件边界和访问审计。"""

import asyncio
import fcntl
import json
import logging
import os
import subprocess
import sys
import time
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from test_maintenance import TOKEN, settings

from agent_platform.api.app import create_app
from agent_platform.api.dependencies import get_actor, get_session
from agent_platform.api.maintenance import LogDownload
from agent_platform.bootstrap.file_logging import RoleFileHandler, safe_line
from agent_platform.modules.diagnostics.logs import LogLimits, LogQuery, LogReader, LogRole, chunks
from agent_platform.modules.identity.schemas import Actor, HumanPermissions
from agent_platform.modules.updates.service import UpdateService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.observability.contracts import ProcessRole
from agent_platform.shared.observability.emitter import MetricsEmitter
from agent_platform.shared.observability.registry import ProcessMetrics
from agent_platform.shared.request_context import request_trace_id


def test_log_progress_and_permissions(tmp_path):
    path = tmp_path / "api.log"
    path.touch(mode=0o600)
    earlier = b'{"message":"first"}\n'
    reader = LogReader(tmp_path)
    for end in (b"\n", b"x"):
        path.write_bytes(earlier + b"x" * (LogLimits.SCAN - 1) + end)
        first = reader.read(LogQuery(file=path.name))
        assert first.before == len(earlier) and not first.lines
        second = reader.read(LogQuery(file=path.name, before=first.before))
        assert second.before is None and json.loads(second.lines[0])["message"] == "first"
    tmp_path.chmod(0o770)
    with pytest.raises(DomainError):
        reader.files()
    with pytest.raises(DomainError):
        reader.open(path.name)
    with pytest.raises(PermissionError):
        RoleFileHandler(settings(tmp_path), LogRole.API)


async def test_download_disconnect(tmp_path):
    path = tmp_path / "api.log"
    path.write_bytes(b"x" * (LogLimits.CHUNK + 5))
    stream = path.open("rb")
    items = chunks(stream)
    assert len(await anext(items)) == LogLimits.CHUNK
    await items.aclose()
    assert stream.closed
    for when in ("http.response.start", "http.response.body"):
        response = LogDownload(path.open("rb"), path.name)

        async def interrupted(event, when=when):
            if event["type"] == when:
                raise OSError("disconnect")

        from starlette.requests import ClientDisconnect

        with pytest.raises(ClientDisconnect):
            await response(
                {"type": "http", "asgi": {"spec_version": "2.4"}}, AsyncMock(), interrupted
            )
        assert response.stream.closed


async def test_audit_failure_stops_access_and_submission(tmp_path, monkeypatch):
    actor = Actor(
        id="x",
        internal_id=3,
        username="tester",
        tenant_id="default",
        is_admin=True,
        permissions=HumanPermissions.ADMIN,
    )
    session = MagicMock()
    session.commit = AsyncMock(side_effect=RuntimeError("audit unavailable"))
    app = create_app(settings(tmp_path))
    app.dependency_overrides[get_actor] = lambda: actor
    app.dependency_overrides[get_session] = lambda: session
    service = UpdateService(settings(tmp_path))
    app.state.updates = service
    open_file = MagicMock()
    fetch = AsyncMock()
    monkeypatch.setattr(LogReader, "open", open_file)
    monkeypatch.setattr(service, "_fetch", fetch)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="https://test/admin/platform/",
    ) as client:
        result = await client.post(
            "system/updates/apply",
            json={
                "generation": "33f09b2a-fbcb-4ab9-9080-422536b19db3",
                "digest": "sha256:" + "1" * 64,
                "version": "1.0.2",
            },
        )
        assert result.status_code == 409
        session.add.assert_not_called()
        session.commit.assert_not_awaited()
        for path in (
            "diagnostics/logs/download?file=api.log",
            "system/updates/status",
            "system/updates/status",
        ):
            assert (await client.get(path)).status_code >= 500
        assert (await client.post("system/updates/check")).status_code >= 500
        assert not service.status_audits
        assert session.commit.await_count == 4
        open_file.assert_not_called()
        fetch.assert_not_awaited()
    await service.close()


@pytest.mark.parametrize("file_first", [True, False])
async def test_metrics_independent_console(tmp_path, monkeypatch, capsys, file_first):
    parent = logging.getLogger("agent_platform")
    metric = logging.getLogger("agent_platform.metrics")
    monkeypatch.setattr(metric, "handlers", [])
    monkeypatch.setattr(metric, "propagate", True)
    monkeypatch.setattr(parent, "handlers", [])
    handler = RoleFileHandler(settings(tmp_path), LogRole.API)
    if file_first:
        parent.addHandler(handler)
    emitter = MetricsEmitter(
        ProcessMetrics(role=ProcessRole.API, instrumented=frozenset()), interval_seconds=30
    )
    emitter.start()
    if not file_first:
        parent.addHandler(handler)
    assert not metric.propagate and len(metric.handlers) == 1
    await emitter.close()
    assert "metrics_snapshot_chunk" in capsys.readouterr().err
    for name in ("agent_platform.metrics", "agent_platform.adapters.pools.metrics"):
        for suffix in ("", ".nested", ".nested.sample"):
            assert not handler.filter(
                logging.LogRecord(name + suffix, logging.INFO, "", 0, "sample", (), None)
            )
        assert handler.filter(
            logging.LogRecord(name + "_business", logging.INFO, "", 0, "sample", (), None)
        )
    handler.close()
    assert not list(tmp_path.glob("*.log"))


async def test_queue_pressure_trace_and_shutdown(tmp_path, monkeypatch, capfd):
    monkeypatch.setattr(RoleFileHandler, "CAPACITY", 2)
    handler = RoleFileHandler(settings(tmp_path), LogRole.WORKER)
    logger = logging.Logger("agent_platform.queue", logging.INFO)
    logger.addHandler(handler)
    trace = "ef6f653a-451d-4110-9bb9-3d3717dd3522"
    with (tmp_path / "worker.lock").open("wb") as lock:
        os.chmod(lock.fileno(), 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        token = request_trace_id.set(trace)
        try:
            started = time.monotonic()
            for _ in range(25):
                logger.warning("Bearer " + TOKEN)
            await asyncio.sleep(0)
            assert time.monotonic() - started < 1 and handler.sink.dropped >= 22
        finally:
            request_trace_id.reset(token)
    await asyncio.to_thread(handler.close)
    assert capfd.readouterr().err.count("累计丢弃") == 1
    rows = (tmp_path / "worker.log").read_text().splitlines()
    assert len(rows) + handler.sink.dropped == 25
    assert all(TOKEN not in line and json.loads(line)["trace_id"] == trace for line in rows)
    for number in (float("inf"), float("-inf"), float("nan")):
        record = logging.LogRecord("agent_platform.http", logging.INFO, "", 0, "", (), None)
        record.platform_event = {"event": "http.request.completed", "elapsed_ms": number}
        assert "elapsed_ms" not in json.loads(safe_line(record, LogRole.API))


def test_fork_and_exit_drain(tmp_path):
    # 独立解释器内派生，避免测试运行器的线程与插件干扰 fork 语义。
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import logging,os,sys
from agent_platform.bootstrap.file_logging import configure_logging,stop_logging
from agent_platform.bootstrap.config import Settings
from agent_platform.modules.diagnostics.logs import LogRole
config=Settings(log_dir=sys.argv[1],secret_key="s"*32,credential_key="k"*32)
configure_logging(config,LogRole.WORKER)
pid=os.fork()
for _ in range(12): logging.getLogger("agent_platform").info("logging.started")
if not pid:
    stop_logging()
    os._exit(0)
assert os.waitpid(pid,0)[1]==0
""",
            str(tmp_path),
        ],
        timeout=20,
        capture_output=True,
    )
    assert result.returncode == 0, result.stderr
    assert len((tmp_path / "worker.log").read_text().splitlines()) == 25


def _celery_spawn(path: str) -> None:
    """模拟 spawn 后只有信号回调、没有继承父日志线程的全新解释器。"""
    os.environ.update(
        AGENT_PLATFORM_SECRET_KEY=TOKEN,
        AGENT_PLATFORM_CREDENTIAL_KEY=TOKEN,
        AGENT_PLATFORM_LOG_DIR=path,
    )
    from agent_platform.entrypoints.worker import celery_app

    logger = logging.getLogger("agent_platform")
    for _ in range(2):
        celery_app.worker_process_init()
        handlers = [item for item in logger.handlers if isinstance(item, RoleFileHandler)]
        assert len(handlers) == 1 and handlers[0].pid == os.getpid()
        logger.info("http.request.completed")
        celery_app.worker_process_shutdown()
        assert handlers[0].stopped


def test_celery_spawn_initializes_own_queue(tmp_path):
    import multiprocessing

    child = multiprocessing.get_context("spawn").Process(
        target=_celery_spawn, args=(str(tmp_path),)
    )
    child.start()
    child.join(40)
    assert child.exitcode == 0
    rows = [json.loads(line) for line in (tmp_path / "worker.log").read_text().splitlines()]
    assert [item["message"] for item in rows] == ["http.request.completed"] * 2


async def test_download_snapshot_does_not_follow_append_or_rotation(tmp_path):
    path = tmp_path / "api.log"
    original = b"a" * (LogLimits.CHUNK + 7)
    path.write_bytes(original)
    stream = path.open("rb")
    response = LogDownload(stream, path.name)
    with path.open("ab") as writer:
        writer.write(b"after response construction")
    first = await anext(response.body_iterator)
    assert first == original[: LogLimits.CHUNK]
    moved = path.rename(tmp_path / "api.log.1")
    path.write_bytes(b"replacement")
    with moved.open("ab") as writer:
        writer.write(b"further append")
    assert [data async for data in response.body_iterator] == [original[LogLimits.CHUNK :]]
    assert stream.closed


def test_listing_keeps_verified_directory(tmp_path, monkeypatch):
    from agent_platform.modules.diagnostics import logs

    directory = tmp_path / "original"
    directory.mkdir()
    for filename in ("api.log", "worker.log"):
        (directory / filename).touch(mode=0o600)
    actual = logs.open_directory
    opened = []

    def swap(path):
        fd = actual(path)
        opened.append(fd)
        if len(opened) == 1:
            directory.rename(tmp_path / "moved")
            directory.mkdir()
        return fd

    monkeypatch.setattr(logs, "open_directory", swap)
    assert LogReader(directory).files() == ["api.log", "worker.log"]
    assert len(opened) == 1
    with pytest.raises(OSError):
        os.fstat(opened[0])


def test_disk_warning_resets_after_success(tmp_path, capfd, monkeypatch):
    handler = RoleFileHandler(settings(tmp_path), LogRole.API)
    logger = logging.Logger("agent_platform.test", logging.INFO)
    logger.addHandler(handler)
    write = handler.sink._write
    try:
        for failing in (True, False, True):
            if failing:
                monkeypatch.setattr(handler.sink, "_write", MagicMock(side_effect=OSError(TOKEN)))
            else:
                monkeypatch.setattr(handler.sink, "_write", write)
            for _ in range(3):
                logger.info("logging.started")
            handler.flush()
            assert handler.sink.warned is failing
    finally:
        handler.close()
    warnings = capfd.readouterr().err
    assert warnings.count("文件日志写入失败") == 2 and TOKEN not in warnings
    assert len((tmp_path / "api.log").read_text().splitlines()) == 3


async def test_api_start_failure_closes_listener(tmp_path, monkeypatch):
    from agent_platform.api import app

    logger = logging.getLogger("agent_platform")
    monkeypatch.setattr(logger, "handlers", [])
    monkeypatch.setattr(logger, "level", logging.INFO)
    observed = []

    def fail(_provider):
        observed.extend(logger.handlers)
        raise ValueError("startup test")

    monkeypatch.setattr(app.SigningKeyProvider, "validate", fail)
    instance = create_app(settings(tmp_path))
    with pytest.raises(ValueError, match="startup test"):
        async with instance.router.lifespan_context(instance):
            pytest.fail("不应进入服务期")
    assert not logger.handlers and len(observed) == 1
    assert observed[0].stopped and not observed[0].writer.alive()
    assert "logging.started" in (tmp_path / "api.log").read_text()


def test_silent_worker_does_not_duplicate_banner(tmp_path, monkeypatch, capsys):
    from agent_platform.bootstrap.file_logging import configure_logging, stop_logging

    logger = logging.getLogger("agent_platform")
    monkeypatch.setattr(logger, "handlers", [])
    monkeypatch.setattr(logger, "level", logging.INFO)
    try:
        configure_logging(settings(tmp_path), LogRole.WORKER)
        for _ in range(2):
            configure_logging(settings(tmp_path), LogRole.WORKER, announce=False)
            logger.info("http.request.completed")
    finally:
        stop_logging()
    assert capsys.readouterr().err.count("文件日志已启用") == 1
    rows = (tmp_path / "worker.log").read_text().splitlines()
    assert [json.loads(row)["message"] for row in rows] == [
        "logging.started",
        "http.request.completed",
        "http.request.completed",
    ]


async def test_status_throttled_commit_does_not_hold_audit_lock(tmp_path):
    from agent_platform.api.maintenance import updates

    config = settings(tmp_path)
    service = UpdateService(config)
    request = MagicMock()
    request.app.state.updates = service
    request.scope = {"route": MagicMock()}
    request.scope["route"].name = "update_status"
    actor = Actor(
        id="admin",
        internal_id=7,
        username="tester",
        tenant_id="default",
        is_admin=True,
        permissions=HumanPermissions.ADMIN,
    )
    session = MagicMock()
    session.commit = AsyncMock()
    try:
        assert await updates(actor, request, session, config) is service
        audit = service.status_audits.copy()

        async def commit():
            assert not service.audit_lock.locked()
            raise RuntimeError("commit failed")

        session.commit.side_effect = commit
        with pytest.raises(RuntimeError, match="commit failed"):
            await updates(actor, request, session, config)
        assert service.status_audits == audit and len(audit) == 1
        assert session.commit.await_count == 2 and session.add.call_count == 1
    finally:
        await service.close()


@pytest.mark.parametrize("symlink", [False, True])
def test_concurrent_lock_creation_keeps_directory_and_permissions(tmp_path, monkeypatch, symlink):
    """复现并发首次创建锁返回 ENOENT，竞争者放入软链时仍须拒绝。"""
    handler = RoleFileHandler(settings(tmp_path), LogRole.API)
    logger = logging.Logger("agent_platform.test", logging.INFO)
    logger.addHandler(handler)
    original = os.open
    calls = []
    lock = tmp_path / "api.lock"

    def racing_open(name, flags, *args, **kwargs):
        if name == lock.name:
            calls.append((flags, kwargs["dir_fd"]))
            if len(calls) == 1:
                if symlink:
                    lock.symlink_to(tmp_path / "outside")
                else:
                    os.close(original(name, flags, *args, **kwargs))
                raise FileNotFoundError
        return original(name, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", racing_open)
    logger.info("logging.started")
    handler.close()
    assert len(calls) == 2
    assert calls[0][1] == calls[1][1] and calls[0][0] & os.O_CREAT
    assert calls[1][0] == calls[0][0] & ~os.O_CREAT
    assert calls[1][0] & os.O_NOFOLLOW and not (tmp_path / "outside").exists()
    if symlink:
        assert handler.sink.warned and not handler.sink.path.exists()
    else:
        assert not handler.sink.warned and len(handler.sink.path.read_text().splitlines()) == 1
