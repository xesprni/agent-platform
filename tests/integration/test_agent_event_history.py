"""真实 ORM 与 HTTP 验证私人历史事件的顺序、字节预算和访问范围，不启动执行器。"""

import httpx
import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from runtime_fixtures import extension_by_uid
from test_agent_worker import environment as environment
from test_agent_worker import start

from agent_platform.api.app import create_app
from agent_platform.api.dependencies import get_actor
from agent_platform.modules.agents.event_history import EventHistoryLimits
from agent_platform.modules.agents.models import AgentEvent, AgentThread
from agent_platform.modules.agents.purge import PurgeState

pytestmark = pytest.mark.integration


async def test_readonly_trace_and_reply_pages_preserve_evidence_and_ownership(
    environment, monkeypatch
):
    database, settings, _, _, actor = environment
    _, _, accepted = await start(environment)
    run_id = accepted["id"]
    entries = [
        ("message.delta", {"content": "甲"}),
        ("tool.started", {"name": "读取名单", "tool_call_id": "call"}),
        ("message.delta", {"content": "乙"}),
        ("tool.completed", {"name": "读取名单", "tool_call_id": "call", "data": "测" * 360}),
        ("message.completed", {"content": "最终回复"}),
    ]
    async with database.sessions.begin() as session:
        run = await extension_by_uid(session, run_id)
        assert run is not None
        for event_type, payload in entries:
            run.event_sequence += 1
            session.add(
                AgentEvent(
                    run_id=run.run_id, sequence=run.event_sequence, type=event_type, payload=payload
                )
            )
        thread_id = run.thread_id
    other = await persisted_actor(
        database,
        ActorFixtureOptions(
            tenant_id=actor.tenant_id, username="other-event-reader", permissions=actor.permissions
        ),
    )
    app = create_app(settings)
    app.state.database = database
    app.dependency_overrides[get_actor] = lambda: actor
    path = f"/admin/riskcenter/agent-runs/{run_id}/events/page"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    ) as client:
        result = await client.get(path)
        assert result.status_code == 200, result.text
        trace = result.json()
        assert trace["run_id"] == run_id and trace["status"] == "QUEUED"
        assert [item["sequence"] for item in trace["items"]] == [2, 4, 5]
        assert trace["has_more"] is False and trace["next_after"] is None
        first = (await client.get(path, params={"kind": "reply", "limit": 1})).json()
        assert first["has_more"] is True and first["next_after"] == 1
        assert first["items"][0]["id"] == f"{run_id}:1"
        assert first["items"][0]["payload"] == {"content": "甲"}
        last = (
            await client.get(path, params={"kind": "reply", "after": first["next_after"]})
        ).json()
        assert [item["payload"] for item in last["items"]] == [{"content": "乙"}]
        assert last["next_after"] is None
        monkeypatch.setattr(EventHistoryLimits, "PAGE_BYTES", 1024)
        small = (await client.get(path)).json()
        assert small["next_after"] == 2
        large = (await client.get(path, params={"after": 2})).json()
        assert large["next_after"] == 4 and [item["payload"] for item in large["items"]] == [
            entries[3][1]
        ]
        tail = (await client.get(path, params={"after": 4})).json()
        assert tail["next_after"] is None and [item["sequence"] for item in tail["items"]] == [5]
        monkeypatch.setattr(EventHistoryLimits, "SINGLE_EVENT_BYTES", 1024)
        assert (await client.get(path, params={"after": 2})).status_code == 413
        for params in [{"kind": "invalid"}, {"after": -1}, {"limit": 101}]:
            assert (await client.get(path, params=params)).status_code == 422
        app.dependency_overrides[get_actor] = lambda: other
        assert (await client.get(path)).status_code == 404
        app.dependency_overrides[get_actor] = lambda: actor.model_copy(
            update={"tenant_id": "other-tenant"}
        )
        assert (await client.get(path, params={"kind": "reply"})).status_code == 404
        app.dependency_overrides[get_actor] = lambda: actor.model_copy(
            update={"permissions": frozenset()}
        )
        assert (await client.get(path)).status_code == 403
        app.dependency_overrides[get_actor] = lambda: actor
        async with database.sessions.begin() as session:
            thread = await session.get(AgentThread, thread_id)
            thread.purge_state = PurgeState.PURGING
        assert (await client.get(path)).status_code == 410
