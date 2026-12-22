"""真实ASGI/ORM验证消息固定运行身份；同文案不表示同一次回复。"""

import httpx
import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from sqlalchemy import select
from test_agent_worker import environment as environment
from test_agent_worker import start

from agent_platform.api.app import create_app
from agent_platform.api.dependencies import get_actor
from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.models import AgentMessage, AgentThread
from agent_platform.modules.agents.schemas import SendMessageCommand
from agent_platform.modules.runs.models import Run

pytestmark = pytest.mark.integration


async def test_messages_preserve_distinct_runs_with_identical_content_and_owner(environment):
    """同文两轮仍返回各自run_id，分页及他人/跨租户读取继续受原边界保护。"""
    database, settings, _, _, actor = environment
    conversations, thread, first = await start(environment)
    await conversations.cancel(first["id"], actor)
    second = await conversations.send(thread["id"], SendMessageCommand(
        content="相同用户输入", idempotency_key=new_id()), actor)
    other = await persisted_actor(database, ActorFixtureOptions(tenant_id=actor.tenant_id, username="other-reader", permissions=actor.permissions))
    async with database.sessions.begin() as session:
        internal_thread_id = await session.scalar(select(AgentThread.id).where(AgentThread.uid == thread["id"]))
        run_ids = list(await session.scalars(select(Run.id).where(Run.uid.in_([first["id"], second["id"]]))))
        # 只植入本测试新建运行的展示记录，不把它们伪称SDK执行成功证据。
        session.add_all([AgentMessage(thread_id=internal_thread_id, run_id=run_id,
            role="assistant", content="相同助手回复") for run_id in run_ids])
    app = create_app(settings)
    app.state.database = database
    app.dependency_overrides[get_actor] = lambda: actor
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(f"/admin/riskcenter/agent-threads/{thread['id']}/messages")
        assert response.status_code == 200
        page = response.json()
        assistants = [item for item in page["items"] if item["role"] == "assistant"]
        assert len(assistants) == 2 and {item["content"] for item in assistants} == {"相同助手回复"}
        assert {item["run_id"] for item in assistants} == {first["id"], second["id"]}
        assert len({item["id"] for item in assistants}) == 2
        assert all(item["run_id"] in {first["id"], second["id"]} for item in page["items"])
        paged = await client.get(f"/admin/riskcenter/agent-threads/{thread['id']}/messages", params={"offset": 1, "limit": 1})
        assert paged.status_code == 200 and paged.json()["total"] == page["total"]
        assert len(paged.json()["items"]) == 1 and paged.json()["items"][0]["run_id"] in {first["id"], second["id"]}
        app.dependency_overrides[get_actor] = lambda: other
        assert (await client.get(f"/admin/riskcenter/agent-threads/{thread['id']}/messages")).status_code == 404
        app.dependency_overrides[get_actor] = lambda: actor.model_copy(update={"tenant_id": "different-tenant"})
        assert (await client.get(f"/admin/riskcenter/agent-threads/{thread['id']}/messages")).status_code == 404
