"""真实HTTP断开/重连SSE不终止独立Worker；仅模型传输使用受控暂停替身。"""

import asyncio
import json
import socket

import httpx
import pytest
import uvicorn
from pydantic import Field
from runtime_fixtures import human_access_token
from sqlalchemy import select
from test_agent_worker import ScriptedModel, start
from test_agent_worker import environment as environment

from agent_platform.api.app import create_app
from agent_platform.modules.agents.models import AgentThread
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.runs.models import Run

pytestmark = pytest.mark.integration


class PausedResponseModel(ScriptedModel):
    """在模型请求内暂停，浏览器连接关闭后仍须由独立Worker继续。"""

    entered: asyncio.Event = Field(default_factory=asyncio.Event)
    release: asyncio.Event = Field(default_factory=asyncio.Event)
    requests_seen: int = 0

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        self.requests_seen += 1
        self.entered.set()
        await self.release.wait()
        return self._reply(messages)


async def test_real_sse_disconnect_keeps_worker_and_reconnects_same_run(environment, monkeypatch):
    database, settings, runtime, persistence, actor = environment
    conversations, thread, accepted = await start(environment, timeout_seconds=None, content="断开事件流后继续")
    # SSE每次循环都使用真实JWT/sid重新鉴权，部署租户必须匹配这个隔离身份。
    api_settings = settings.model_copy(update={"bootstrap_tenant_id": actor.tenant_id})
    token = await human_access_token(database, api_settings, actor)
    model = PausedResponseModel()
    monkeypatch.setattr(AgentWorker, "HEARTBEAT_SECONDS", 0.1)
    worker_task = asyncio.create_task(AgentWorker(
        database, settings, runtime, persistence, model_override=model).execute(accepted["id"]))
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(create_app(api_settings), log_level="error", access_log=False))
    server_task = asyncio.create_task(server.serve(sockets=[listener]))
    endpoint = f"http://127.0.0.1:{listener.getsockname()[1]}"
    try:
        async with asyncio.timeout(10):
            await model.entered.wait()
            for _ in range(500):
                if server.started:
                    break
                await asyncio.sleep(0.01)
            assert server.started
        headers = {"Authorization": f"Bearer {token}"}
        path = f"/admin/riskcenter/agent-runs/{accepted['id']}/events"
        async with httpx.AsyncClient(base_url=endpoint, headers=headers, timeout=10, trust_env=False) as client:
            cursor = None
            async with client.stream("GET", path) as response:
                assert response.status_code == 200
                async for line in response.aiter_lines():
                    if line.startswith("id: "):
                        cursor = line.removeprefix("id: ")
                        break
            assert cursor is not None and cursor.startswith(f"{accepted['id']}:")
            # 覆盖SSE轮询周期与多次真实续租，避免只在TCP关闭前一瞬间检查状态。
            await asyncio.sleep(0.6)
            current = await conversations.get_run(accepted["id"], actor)
            assert current["status"] == "RUNNING" and not worker_task.done()
            async with database.sessions() as session:
                row = await session.scalar(select(Run).where(Run.uid == accepted["id"]))
                selected = await session.scalar(select(AgentThread).where(AgentThread.uid == thread["id"]))
                assert row.deadline is None and row.attempt == 1
                assert selected.active_run_id == row.id
            model.release.set()
            await asyncio.wait_for(worker_task, 10)
            completed = await conversations.get_run(accepted["id"], actor)
            assert completed["status"] == "SUCCEEDED" and model.requests_seen == 1
            assert "断开事件流后继续" in completed["result"]["content"]
            async with client.stream("GET", path, headers={"Last-Event-ID": cursor}) as response:
                assert response.status_code == 200
                frames = [json.loads(line.removeprefix("data: ")) async for line in response.aiter_lines()
                          if line.startswith("data: ")]
            sequence = int(cursor.split(":")[1])
            assert frames and all(frame["id"].startswith(f"{accepted['id']}:") for frame in frames)
            assert all(frame["sequence"] > sequence for frame in frames)
            assert any(frame["type"] == "run.status" and frame["payload"]["status"] == "SUCCEEDED" for frame in frames)
    finally:
        model.release.set()
        if not worker_task.done():
            worker_task.cancel()
        await asyncio.gather(worker_task, return_exceptions=True)
        server.should_exit = True
        await asyncio.wait_for(server_task, 10)
        listener.close()
