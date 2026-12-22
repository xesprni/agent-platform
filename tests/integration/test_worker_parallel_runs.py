"""两个独立运行在真实 Celery prefork 进程中重叠执行；不是吞吐量基准。"""

import asyncio
import json
import os
import signal
import subprocess
import threading
import time
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from sqlalchemy import select
from sqlalchemy.engine import make_url
from test_schedules import scheduled as scheduled

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import new_id
from agent_platform.entrypoints.worker.celery_app import app
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    CreatePolicyCommand,
    PublishCommand,
    RevisionCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.connections.schemas import CreateConnectionCommand
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.runs.models import (
    TERMINAL_STATUSES,
    Run,
    RunAttempt,
    RunSnapshot,
    RunStatus,
)
from agent_platform.modules.runs.schemas import EvaluationCommand
from agent_platform.modules.runs.service import RunService

pytestmark = pytest.mark.integration


class ParallelLimits:
    """合成用例的固定资源上限，所有阻塞必须能自行退出。"""

    RUNS = 2
    SOURCE_TIMEOUT_SECONDS = 30
    ENTER_TIMEOUT_SECONDS = 20
    FINISH_TIMEOUT_SECONDS = 20
    SOURCE_SAMPLE_TIME = "2026-10-23T00:00:00Z"
    SOURCE_MAX_AGE_SECONDS = 31536000


@pytest.fixture(autouse=True)
def local_dependencies_only() -> None:
    """写入前核对显式测试 MySQL 端口及注入的本机 Redis 端点。"""
    settings = Settings()
    address = make_url(settings.database_url)
    broker = make_url(settings.redis_url)
    assert address.host == "127.0.0.1" and address.port == int(os.environ["AGENT_PLATFORM_TEST_MYSQL_PORT"]) and not address.query
    assert broker.host == "127.0.0.1" and broker.port == make_url(os.environ["AGENT_PLATFORM_REDIS_URL"]).port and not broker.query


async def test_distinct_runs_overlap_in_distinct_prefork_processes(scheduled, tmp_path):
    """双请求屏障证明重叠；持久环境 PID 证明不同执行进程，分别核对快照与终态。"""
    database, settings, actor, _ = scheduled
    address = make_url(settings.database_url)
    assert address.host == "127.0.0.1" and address.port == int(os.environ["AGENT_PLATFORM_TEST_MYSQL_PORT"]) and not address.query
    both_entered, release = threading.Event(), threading.Event()
    lock = threading.Lock()
    calls = 0

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            nonlocal calls
            with lock:
                calls += 1
                if calls == ParallelLimits.RUNS:
                    both_entered.set()
            release.wait(timeout=ParallelLimits.SOURCE_TIMEOUT_SECONDS)
            body = json.dumps({"count": 9, "event_time": ParallelLimits.SOURCE_SAMPLE_TIME, "available_at": ParallelLimits.SOURCE_SAMPLE_TIME, "watermark": ParallelLimits.SOURCE_SAMPLE_TIME}).encode()
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, format: str, *args: object) -> None:
            """合成源不打印请求；断言和持久证据提供诊断。"""

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    source_thread = threading.Thread(target=server.serve_forever, daemon=True)
    source_thread.start()
    child = None
    source_id = None
    run_ids: list[str] = []
    runs = RunService(database, settings)
    log_path = tmp_path / "parallel-worker.log"
    try:
        async with database.sessions() as session:
            connections = ConnectionService(session, settings)
            source = await connections.create(
                CreateConnectionCommand(
                    name="双进程合成源",
                    kind="http",
                    config={
                        "base_url": f"http://127.0.0.1:{server.server_port}",
                        "read_timeout_seconds": ParallelLimits.SOURCE_TIMEOUT_SECONDS,
                    },
                ),
                actor,
            )
            source_id = source["id"]
            snapshot = await connections.snapshot(source_id, 1, actor)
            rules = RuleService(session, settings)
            policy = await rules.create_policy(
                CreatePolicyCommand(name="双进程独立运行验收", scenario=new_id()),
                actor,
            )
            change = await rules.create(
                policy.uid,
                CreateChangeCommand(
                    bundle={
                        "schema_version": 2,
                        "graph": {
                            "nodes": [
                                {
                                    "id": "data",
                                    "kind": "data",
                                    "config": {"operation_ref": "lookup"},
                                },
                                {
                                    "id": "result",
                                    "kind": "output",
                                    "bindings": {"count": "nodes.data.count"},
                                    "config": {"input_schema": {"type": "object", "properties": {"count": {"type": "integer", "x-feature-unit": "count"}}}},
                                },
                            ]
                        },
                        "connections": {"source": snapshot.model_dump(mode="json")},
                        "operations": {
                            "lookup": {
                                "connection_ref": "source",
                                "path": "/data",
                                "timeout_seconds": ParallelLimits.SOURCE_TIMEOUT_SECONDS,
                                "outputs": {"count": "count"},
                                "features": {"count": {
                                    "value_schema": {"type": "integer"}, "unit": "count",
                                    "window": {"kind": "none"}, "missing": "fail",
                                    "freshness": {"kind": "bounded", "max_age_seconds": ParallelLimits.SOURCE_MAX_AGE_SECONDS},
                                    "temporal": {"kind": "source", "event_time_path": "event_time",
                                                 "available_at_path": "available_at", "watermark_path": "watermark"},
                                }},
                            }
                        },
                    }
                ),
                actor,
            )
            revision = RevisionCommand(expected_revision=1)
            await rules.check(change.uid, revision, actor)
            await rules.submit_review(change.uid, revision, actor)
            await rules.approve(change.uid, revision, actor)
            await rules.publish(change.uid, PublishCommand(idempotency_key=new_id()), actor)
        for _ in range(ParallelLimits.RUNS):
            accepted = await runs.submit(
                EvaluationCommand(
                    business_id="validation-business",
                    request_id=new_id(),
                    scenario=policy.scenario,
                    subject_id="synthetic",
                    event_time=datetime.now(UTC),
                    data={},
                ),
                actor,
            )
            run_ids.append(accepted.uid)
        queue = f"parallel-test-{new_id()}"
        with log_path.open("wb") as log:
            child = await asyncio.to_thread(
                subprocess.Popen,
                [
                    ".venv/bin/celery",
                    "-A",
                    "agent_platform.entrypoints.worker.celery_app:app",
                    "worker",
                    "--pool=prefork",
                    f"--concurrency={ParallelLimits.RUNS}",
                    "-Q",
                    queue,
                    f"--hostname={queue}@%h",
                    "--loglevel=WARNING",
                    "--without-gossip",
                    "--without-mingle",
                    "--without-heartbeat",
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            for run_id in run_ids:
                await asyncio.to_thread(
                    app.send_task, "agent_platform.rule", args=[run_id], queue=queue, retry=False
                )
            assert await asyncio.to_thread(
                both_entered.wait,
                ParallelLimits.ENTER_TIMEOUT_SECONDS,
            ), log_path.read_text()
            active = [await runs.get(run_id, actor) for run_id in run_ids]
            assert all(row.status == RunStatus.RUNNING for row in active)
            async with database.sessions() as session:
                attempts = (
                    await session.scalars(
                        select(RunAttempt).where(
                            RunAttempt.run_id.in_(select(Run.id).where(Run.uid.in_(run_ids))),
                        )
                    )
                ).all()
                assert len(attempts) == ParallelLimits.RUNS
                pids = {item.environment["process_id"] for item in attempts}
                assert len(pids) == ParallelLimits.RUNS
                assert os.getpid() not in pids and child.pid not in pids
            release.set()
            deadline = time.monotonic() + ParallelLimits.FINISH_TIMEOUT_SECONDS
            while time.monotonic() < deadline:
                completed = [await runs.get(run_id, actor) for run_id in run_ids]
                if all(row.status == RunStatus.SUCCEEDED for row in completed):
                    break
                await asyncio.sleep(0.1)
            assert all(row.status == RunStatus.SUCCEEDED for row in completed), log_path.read_text()
            assert all(row.result == {"count": 9} and row.attempt == 1 for row in completed)
            assert calls == ParallelLimits.RUNS
            async with database.sessions() as session:
                snapshots = (
                    await session.scalars(
                        select(RunSnapshot).where(
                            RunSnapshot.run_id.in_(select(Run.id).where(Run.uid.in_(run_ids))),
                        )
                    )
                ).all()
                assert len(snapshots) == ParallelLimits.RUNS
                assert {row.run_id for row in snapshots} == {row.id for row in completed}
    finally:
        release.set()
        if child is not None and child.poll() is None:
            os.killpg(child.pid, signal.SIGTERM)
            try:
                await asyncio.to_thread(child.wait, timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                await asyncio.to_thread(child.wait, timeout=5)
        await asyncio.to_thread(server.shutdown)
        server.server_close()
        await asyncio.to_thread(source_thread.join, timeout=5)
        for run_id in run_ids:
            row = await runs.get(run_id, actor)
            if row.status not in TERMINAL_STATUSES:
                await runs.cancel(run_id, actor)
        if source_id is not None:
            async with database.sessions() as session:
                await ConnectionService(session, settings).set_enabled(source_id, False, actor)
