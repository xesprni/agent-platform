"""请求关联同源、并发隔离、日志脱敏与流式透传验证。"""

import asyncio
import json
import logging
import subprocess
import sys
from types import SimpleNamespace
from uuid import UUID

import httpx
import pytest
from fastapi import Body, Request
from sqlalchemy.exc import IntegrityError

from agent_platform.api.app import create_app
from agent_platform.api.middleware.request_logging import RequestLoggingMiddleware
from agent_platform.bootstrap.config import Settings
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.request_context import request_trace_id


@pytest.mark.parametrize("failure", ["none", "domain", "integrity", "unknown", "validation"])
async def test_response_error_and_log_share_server_trace_without_secrets(caplog, failure):
    app = create_app(
        Settings(_env_file=None, secret_key="test-only-key-" * 4, credential_key="test-only")
    )

    @app.get("/test-request/{identifier}")
    async def probe(identifier: str, request: Request):
        if failure == "domain":
            raise DomainError("TEST_DENIED", "操作被拒绝", 403)
        if failure == "integrity":
            raise IntegrityError("secret-statement", None, ValueError("secret-driver"))
        if failure == "unknown":
            raise RuntimeError("secret-driver")
        return {"trace_id": request_trace_id.get()}

    @app.post("/test-validation")
    async def validate(count: int = Body(...)):
        return {"count": count}

    caplog.set_level(logging.INFO, logger="agent_platform.http")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        if failure == "validation":
            response = await client.post("/test-validation", json={"password": "secret-body"})
        else:
            response = await client.get(
                "/test-request/secret-path?password=secret-query",
                headers={"X-Trace-ID": "secret-attacker"},
            )
    assert (
        response.status_code
        == {"none": 200, "domain": 403, "integrity": 409, "unknown": 500, "validation": 422}[
            failure
        ]
    )
    trace_id = response.headers["x-trace-id"]
    assert UUID(trace_id).version == 4
    assert response.json()["trace_id"] == trace_id
    records = [
        json.loads(record.message)
        for record in caplog.records
        if record.name == "agent_platform.http"
    ]
    assert len(records) == 1 and records[0]["trace_id"] == trace_id
    assert records[0]["status"] == response.status_code
    assert records[0]["elapsed_ms"] >= 0
    assert "secret" not in caplog.text
    assert "secret" not in response.text
    assert request_trace_id.get() is None


async def test_concurrent_request_context_isolated_and_reset():
    app = create_app(
        Settings(_env_file=None, secret_key="test-only-key-" * 4, credential_key="test-only")
    )
    arrived = 0
    ready = asyncio.Event()

    @app.get("/concurrent-trace")
    async def probe():
        nonlocal arrived
        before = request_trace_id.get()
        arrived += 1
        if arrived == 2:
            ready.set()
        await ready.wait()
        assert request_trace_id.get() == before
        return {"trace_id": before}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        first, second = await asyncio.gather(
            client.get("/concurrent-trace"), client.get("/concurrent-trace")
        )
    assert first.json()["trace_id"] != second.json()["trace_id"]
    assert first.json()["trace_id"] == first.headers["x-trace-id"]
    assert second.json()["trace_id"] == second.headers["x-trace-id"]
    assert request_trace_id.get() is None


async def test_middleware_streams_first_chunk_before_source_finishes():
    first_sent = asyncio.Event()
    finish = asyncio.Event()
    messages = []

    async def source(scope, receive, send):
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"text/event-stream")],
            }
        )
        await send({"type": "http.response.body", "body": b"data: first\n\n", "more_body": True})
        await finish.wait()
        await send({"type": "http.response.body", "body": b"data: last\n\n", "more_body": False})

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        messages.append(message)
        if message.get("body") == b"data: first\n\n":
            first_sent.set()

    task = asyncio.create_task(
        RequestLoggingMiddleware(source)(
            {
                "type": "http",
                "method": "GET",
                "path": "/stream",
                "route": SimpleNamespace(path="/stream"),
            },
            receive,
            send,
        )
    )
    try:
        await asyncio.wait_for(first_sent.wait(), 1)
        assert not task.done()
        assert len(messages) == 2
    finally:
        finish.set()
        await task
    assert messages[-1]["body"] == b"data: last\n\n"
    assert request_trace_id.get() is None


async def test_default_process_emits_actual_structured_request_log():
    """未预设业务 logger 的独立进程也输出关联日志，不能只依赖 caplog 打开 INFO。"""
    script = """
import asyncio
from agent_platform.api.middleware.request_logging import RequestLoggingMiddleware
async def app(scope,receive,send):
    await send({'type':'http.response.start','status':204,'headers':[]})
    await send({'type':'http.response.body','body':b''})
async def receive(): return {'type':'http.request','body':b''}
async def send(message): pass
asyncio.run(RequestLoggingMiddleware(app)({'type':'http','method':'GET','path':'/hidden'},receive,send))
"""
    process = await asyncio.to_thread(
        subprocess.run, [sys.executable, "-c", script], capture_output=True, timeout=10
    )
    assert process.returncode == 0
    record = json.loads(process.stderr)
    assert record["event"] == "http.request.completed"
    assert record["status"] == 204
    assert record["route"] == "<unmatched>"
    assert UUID(record["trace_id"]).version == 4
