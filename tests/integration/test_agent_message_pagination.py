"""真实ORM/ASGI验证长会话尾页与双向稳定游标；不启动模型、不修改既有用户会话。"""

from datetime import datetime, timedelta

import httpx
import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from sqlalchemy import select
from test_agent_worker import environment as environment
from test_agent_worker import start

from agent_platform.api.app import create_app
from agent_platform.api.dependencies import get_actor
from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.message_contracts import AgentMessagePageQuery
from agent_platform.modules.agents.models import AgentEvent, AgentMessage, AgentThread
from agent_platform.modules.agents.reply_history import ReplyPreviewLimits
from agent_platform.modules.agents.schemas import CreateThreadCommand, SendMessageCommand
from agent_platform.modules.runs.models import Run

pytestmark = pytest.mark.integration


async def test_tail_history_and_incremental_pages_are_contiguous_during_new_messages(environment):
    database, settings, _, _, actor = environment
    conversations, thread, accepted = await start(environment)
    stamp = datetime(2030, 1, 1)
    async with database.sessions.begin() as session:
        thread_id = await session.scalar(select(AgentThread.id).where(AgentThread.uid == thread["id"]))
        run_id = await session.scalar(select(Run.id).where(Run.uid == accepted["id"]))
        initial = await session.scalar(select(AgentMessage).where(AgentMessage.thread_id == thread_id))
        # 同一时间戳覆盖分页边界；最后插入的旧时间消息验证必须用(created_at,id)，不能只靠行键。
        rows = [AgentMessage(uid=new_id(), thread_id=thread_id, run_id=run_id,
                    role="assistant", content=f"history-{index}", created_at=stamp) for index in range(205)]
        backdated = AgentMessage(uid=new_id(), thread_id=thread_id, run_id=run_id,
                    role="assistant", content="older-timestamp", created_at=initial.created_at - timedelta(days=1))
        session.add_all([*rows, backdated])
        await session.flush()
        expected = [backdated.uid, initial.uid, *[row.uid for row in rows]]
    app = create_app(settings)
    app.state.database = database
    app.dependency_overrides[get_actor] = lambda: actor
    url = f"/admin/riskcenter/agent-threads/{thread['id']}/messages"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as client:
        legacy = await client.get(url)
        assert legacy.status_code == 200
        assert set(legacy.json()) == {"items", "total"}
        assert [item["id"] for item in legacy.json()["items"]] == expected[:100]
        page = (await client.get(f"{url}/page")).json()
        assert [item["id"] for item in page["items"]] == expected[-100:]
        assert page["has_more"] is True and page["before_cursor"] == expected[-100]
        assert page["total"] == len(expected)
        assert all(item["run_id"] == accepted["id"] for item in page["items"])
        collected = [item["id"] for item in page["items"]]
        tail_anchor = collected[-1]
        # 新消息在翻历史期间写入，旧游标区间仍不重叠、不遗漏；新消息走after独立补齐。
        async with database.sessions.begin() as session:
            appended = [AgentMessage(uid=new_id(), thread_id=thread_id, run_id=run_id,
                            role="assistant", content=f"new-{index}", created_at=stamp + timedelta(seconds=1))
                        for index in range(105)]
            session.add_all(appended)
            await session.flush()
            new_ids = [row.uid for row in appended]
        while page["has_more"]:
            response = await client.get(f"{url}/page", params={"before": page["before_cursor"]})
            assert response.status_code == 200
            page = response.json()
            collected = [item["id"] for item in page["items"]] + collected
        assert collected == expected and len(set(collected)) == len(expected)
        assert page["before_cursor"] is None and page["total"] == len(expected) + len(new_ids)
        response = await client.get(f"{url}/page", params={"after": tail_anchor})
        assert response.status_code == 200
        increment = response.json()
        assert [item["id"] for item in increment["items"]] == new_ids[:100]
        assert increment["has_more"] is True and increment["before_cursor"] is None
        increment = (await client.get(f"{url}/page", params={"after": increment["items"][-1]["id"]})).json()
        assert [item["id"] for item in increment["items"]] == new_ids[100:]
        assert increment["has_more"] is False
        newest = (await client.get(f"{url}/page", params={"limit": 2})).json()
        assert [item["id"] for item in newest["items"]] == new_ids[-2:]
        for direction, anchor in [("after", new_ids[-1]), ("before", expected[0])]:
            empty = (await client.get(f"{url}/page", params={direction: anchor})).json()
            assert empty["items"] == [] and empty["has_more"] is False and empty["before_cursor"] is None


async def test_cursor_scope_empty_pages_and_query_validation_preserve_private_thread_boundaries(environment):
    database, settings, _, _, actor = environment
    conversations, thread, _ = await start(environment)
    empty_thread = await conversations.create(CreateThreadCommand(profile_id=thread["profile_id"]), actor)
    other_thread = await conversations.create(CreateThreadCommand(profile_id=thread["profile_id"]), actor)
    await conversations.send(other_thread["id"], SendMessageCommand(content="其他会话私有正文", idempotency_key=new_id()), actor)
    foreign = (await conversations.messages(other_thread["id"], actor, 0, 1))["items"][0]["id"]
    own = (await conversations.messages(thread["id"], actor, 0, 1))["items"][0]["id"]
    other = await persisted_actor(database, ActorFixtureOptions(tenant_id=actor.tenant_id,
        username="page-other-reader", permissions=actor.permissions))
    app = create_app(settings)
    app.state.database = database
    app.dependency_overrides[get_actor] = lambda: actor
    url = f"/admin/riskcenter/agent-threads/{thread['id']}/messages/page"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as client:
        empty = await client.get(f"/admin/riskcenter/agent-threads/{empty_thread['id']}/messages/page")
        assert empty.json() == {"items": [], "total": 0, "has_more": False, "before_cursor": None, "reply_previews": {}}
        for direction in ["before", "after"]:
            for cursor in [foreign, new_id(), "not-a-uuid"]:
                rejected = await client.get(url, params={direction: cursor})
                assert rejected.status_code == 404
                assert "其他会话私有正文" not in rejected.text
        for query in [{"before": own, "after": own}, {"limit": 0}, {"limit": 101}, {"before": ""}]:
            assert (await client.get(url, params=query)).status_code == 422
        app.dependency_overrides[get_actor] = lambda: other
        assert (await client.get(url)).status_code == 404
        assert (await client.get(url, params={"before": own})).status_code == 404
        app.dependency_overrides[get_actor] = lambda: actor.model_copy(update={"tenant_id": "another-tenant"})
        assert (await client.get(url, params={"after": own})).status_code == 404


@pytest.mark.parametrize("long_prefix", ["字", " "])
async def test_legacy_blank_assistant_preview_limits_and_off_page_final_answer(environment, long_prefix):
    database, _, _, _, actor = environment
    service, thread, accepted = await start(environment)
    await service.cancel(accepted["id"], actor)
    async with database.sessions.begin() as session:
        run_id = await session.scalar(select(Run.id).where(Run.uid == accepted["id"]))
        thread_id = await session.scalar(select(AgentThread.id).where(AgentThread.uid == thread["id"]))
        old = AgentMessage(thread_id=thread_id, run_id=run_id, role="assistant", content=" \n\t")
        session.add(old)
        session.add_all(AgentEvent(run_id=run_id, sequence=index + 1, type="message.delta",
            payload={"content": "文"}) for index in range(ReplyPreviewLimits.EVENTS + 1))
        await session.flush()
        old_id = old.uid
    tail = await service.message_page(thread["id"], AgentMessagePageQuery(limit=1), actor)
    assert tail.items[0].id == old_id and tail.items[0].content == " \n\t"
    assert tail.reply_previews[accepted["id"]].model_dump() == {
        "content": "文" * ReplyPreviewLimits.EVENTS, "truncated": True,
    }
    async with database.sessions.begin() as session:
        first_event = await session.scalar(select(AgentEvent).where(
            AgentEvent.run_id == run_id, AgentEvent.sequence == 1))
        first_event.payload = {"content": long_prefix * ReplyPreviewLimits.CHARACTERS + "尾"}
    limited = await service.message_page(thread["id"], AgentMessagePageQuery(after=old_id), actor)
    assert limited.reply_previews[accepted["id"]].model_dump() == {
        "content": (long_prefix * ReplyPreviewLimits.CHARACTERS).strip(), "truncated": True,
    }
    async with database.sessions.begin() as session:
        answer = AgentMessage(thread_id=thread_id, run_id=run_id, role="assistant", content="最终回复")
        session.add(answer)
        await session.flush()
        answer_id = answer.uid
    earlier = await service.message_page(thread["id"], AgentMessagePageQuery(before=answer_id, limit=1), actor)
    assert earlier.items[0].id == old_id and not earlier.reply_previews
