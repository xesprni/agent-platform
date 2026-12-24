"""隔离库验收完整角色链路。只替换模型网络传输，使用真实 SDK、应用凭据和会话。"""

import asyncio
import json
import os
from datetime import timedelta
from unittest.mock import AsyncMock
from uuid import UUID

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from identity_fixtures import ActorFixtureOptions, persisted_actor
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from runtime_fixtures import human_access_token
from sqlalchemy import func, select
from test_agent_worker import ScriptedModel

from agent_platform.adapters.agent_runtime.persistence import (
    AgentPersistenceFactory,
    PersistenceOptions,
)
from agent_platform.api.app import create_app
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, database_now, new_id
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    CreateAgentCommand,
    ModelCapabilities,
    ModelConnectionCommand,
    ModelCredential,
    RequestModelSelection,
    UpdateAgentCommand,
)
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.applications.constants import ApplicationLimits
from agent_platform.modules.applications.models import Application, ApplicationRateBucket
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.bots import remote
from agent_platform.modules.bots.collaboration import Collaboration, Delivery
from agent_platform.modules.bots.fleet import Fleet
from agent_platform.modules.bots.items import Tasks
from agent_platform.modules.bots.models import Chain, Remote, Turn
from agent_platform.modules.bots.schemas import (
    BotInput,
    ChatInput,
    Delegate,
    Limits,
    MemoryInput,
    Send,
    State,
    Transition,
)
from agent_platform.modules.identity.access_bootstrap import AccessBootstrapService
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.runs.models import Run, RunStatus
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


class BotModel(ScriptedModel):
    """检测真实工具参数、恢复载荷和当前系统上下文。"""

    target: str = ""
    seen: str = ""

    def _reply(self, messages: list[BaseMessage]) -> ChatResult:
        self.seen = str(messages[0].content)
        text = str(messages[-1].content)
        if isinstance(messages[-1], HumanMessage) and "请确认" in text:
            call = {
                "name": Limits.TOOL,
                "args": {
                    "question": "发布简报吗？",
                    "context": "已完成检查",
                    "choices": ["发布", "暂缓"],
                },
                "id": new_id(),
            }
        elif isinstance(messages[-1], HumanMessage) and "请委派" in text:
            call = {
                "name": Limits.DELEGATE,
                "args": {"target": self.target, "kind": "question", "content": "请核对统计口径"},
                "id": new_id(),
            }
        else:
            return ChatResult(
                generations=[ChatGeneration(message=AIMessage(content="已收到：" + text))]
            )
        return ChatResult(
            generations=[ChatGeneration(message=AIMessage(content="", tool_calls=[call]))]
        )


async def seed(database, settings, actor):
    """生成两个可切换的已发布修订。"""
    async with database.sessions() as session:
        model = await AgentAssetService(session, settings).create_model(
            ModelConnectionCommand(
                capabilities=ModelCapabilities(
                    streaming=True, structured_output=False, temperature=False, top_p=False
                ),
                name="验收模型",
                base_url="https://model.invalid/v1",
                model_ids=["fake"],
                credential=ModelCredential(api_key="fixture"),
            ),
            actor,
        )
        config = AgentConfig(
            model=RequestModelSelection(connection_id=str(model["id"]), model_id="fake")
        )
        profiles = AgentProfileService(session, settings)
        profile = await profiles.create(CreateAgentCommand(name="业务助手", config=config), actor)
        await profiles.publish(profile["id"], 1, actor)
        await profiles.update(
            profile["id"], UpdateAgentCommand(expected_revision=1, config=config), actor
        )
        await profiles.publish(profile["id"], 2, actor)
        return profile["id"]


@pytest.fixture
async def env():
    if os.environ.get("BOT_ISOLATED_QA") != "1":
        pytest.skip("请显式指定隔离数据库并设置 BOT_ISOLATED_QA=1")
    settings = Settings(bootstrap_tenant_id="bot-" + new_id())
    database = Database(settings)
    actor = await persisted_actor(
        database,
        ActorFixtureOptions(
            tenant_id=settings.bootstrap_tenant_id, is_admin=True, password_hash="fixture"
        ),
    )
    async with database.sessions.begin() as session:
        await AccessBootstrapService(session).ensure_admin(
            await session.get(Identity, actor.internal_id)
        )
    token = await human_access_token(database, settings, actor)
    uid = await seed(database, settings, actor)
    model = BotModel()
    runtime = Runtime(database, settings)
    persistence = await AgentPersistenceFactory(
        PersistenceOptions(database_url=settings.database_url)
    ).open()
    app = create_app(settings)
    app.state.database = database
    worker = AgentWorker(database, settings, runtime, persistence, model_override=model)
    async with AsyncClient(transport=ASGITransport(app), base_url="https://example.test") as client:
        try:
            yield (
                database,
                actor,
                client,
                {"Authorization": "Bearer " + token},
                worker,
                model,
                BotInput(
                    name="总控",
                    description="及时交付",
                    soul_prompt="仔细核验",
                    agent_uid=UUID(uid),
                    agent_revision=1,
                ),
            )
        finally:
            await persistence.close()
            await runtime.close()
            await database.close()


async def test_fleet_and_decision(env):
    db, actor, client, auth, worker, model, command = env
    fleet = Fleet(db, actor)
    tasks = Tasks(db, actor)
    uid = (await fleet.save(command)).uid
    home = (await fleet.workspace(uid)).chats[0]
    assert home.home
    fact = (await fleet.memory(uid, MemoryInput(topic="偏好", content="先说结论"))).uid
    send = Send(content="你好", request_id=UUID(new_id()))
    run = await tasks.send(uid, home.uid, send)
    await worker.execute(run.uid)
    assert "先说结论" in model.seen
    await fleet.save(command.model_copy(update={"revision": 1, "agent_revision": 2}), uid)
    assert (await tasks.send(uid, home.uid, send)).uid == run.uid
    assert (await fleet.workspace(uid)).memories[0].uid == fact
    await fleet.memory(uid, MemoryInput(topic="偏好", content="使用中文", revision=1), fact)
    await fleet.forget(uid, fact, 2)
    next_run = await tasks.send(uid, home.uid, Send(content="再次问候", request_id=UUID(new_id())))
    await worker.execute(next_run.uid)
    history = await fleet.history(uid, home.uid)
    assert len(history.turns) == 2 and history.turns[0].thread_uid != history.turns[1].thread_uid
    assert "先说结论" not in model.seen
    side = await tasks.create(uid, ChatInput(title="决策", done_means="确认后回复"))
    turn = await tasks.send(uid, side.uid, Send(content="请确认", request_id=UUID(new_id())))
    await worker.execute(turn.uid)
    item = (await fleet.workspace(uid)).items[0]
    assert item.state == State.NEEDS
    assert (await fleet.team()).bots[0].needs == 1
    decision = Transition(revision=item.revision, state=State.ACTIVE, note="暂缓")
    responses = await asyncio.gather(
        *(tasks.transition(uid, item.uid, decision) for _ in range(2)), return_exceptions=True
    )
    assert (
        sum(isinstance(value, DomainError) and value.status_code == 409 for value in responses) == 1
    )
    await worker.execute(turn.uid)
    turn_view = (await fleet.history(uid, side.uid)).turns[0]
    assert turn_view.status == RunStatus.SUCCEEDED and "暂缓" in turn_view.output
    assert len((await fleet.history(uid, home.uid)).turns) == 2
    await fleet.archive(uid, 2)
    assert not (await fleet.team()).bots


async def test_delegation(env):
    db, actor, client, auth, worker, model, command = env
    fleet = Fleet(db, actor)
    a = (await fleet.save(command)).uid
    b = (await fleet.save(command.model_copy(update={"name": "财务", "partners": [a]}))).uid
    model.target = b
    await fleet.save(command.model_copy(update={"revision": 1, "partners": [b]}), a)
    other = await persisted_actor(db, ActorFixtureOptions(tenant_id=new_id()))
    with pytest.raises(DomainError):
        await Fleet(db, other).workspace(a)
    path = f"/admin/platform/bots/{a}/chats/home/delegate"
    denied = await client.post(
        path,
        headers=auth,
        json={"target": new_id(), "kind": "question", "content": "测试", "request_id": new_id()},
    )
    assert denied.status_code == 404
    async with db.sessions() as session:
        assert await session.scalar(
            select(AuditRecord.id).where(
                AuditRecord.tenant_id == actor.tenant_id,
                AuditRecord.action == "bot.dispatch.rejected",
            )
        )
    request = {"target": b, "kind": "handoff", "content": "请核对", "request_id": new_id()}
    answers = await asyncio.gather(
        *(client.post(path, headers=auth, json=request) for _ in range(2))
    )
    assert [r.status_code for r in answers] == [200, 200], answers[0].text
    assert answers[0].json() == answers[1].json()
    for index in range(2):
        if index:
            first = await Tasks(db, actor).send(
                a, "home", Send(content="请委派", request_id=UUID(new_id()))
            )
            await worker.execute(first.uid)
        side = (await fleet.workspace(b)).chats[1]
        child = (await fleet.history(b, side.uid)).turns[0]
        await worker.execute(child.uid)
        # 候选扫描与另一事务的正式投递允许交叠，不能反向争锁或重复回报。
        await asyncio.gather(*(Collaboration(db).reconcile() for _ in range(4)))
        history = await fleet.history(a, "home")
        assert len(history.messages) == (index + 1) * 2
        assert (
            history.messages[-1].kind == "reply"
            and history.messages[-1].correlation_id == history.messages[-2].correlation_id
        )
        assert history.messages[-2].kind == ("question" if index else "handoff")
        wake = history.turns[-1]
        assert wake.status == RunStatus.QUEUED
        await worker.execute(wake.uid)
        assert (await fleet.history(a, "home")).turns[-1].status == RunStatus.SUCCEEDED


async def test_public(env):
    db, actor, client, auth, worker, model, command = env

    async def register():
        response = await client.post(
            "/admin/platform/applications",
            headers=auth,
            json={"name": new_id(), "operation_id": new_id()},
        )
        assert response.status_code == 201, response.text
        app = response.json()["id"]
        issued = await client.post(
            f"/admin/platform/applications/{app}/credentials",
            headers=auth,
            json={"name": "测试", "operation_id": new_id()},
        )
        return app, {"Authorization": "Bearer " + issued.json()["client_secret"]}

    app, access = await register()
    second, foreign = await register()
    uid = (
        await Fleet(db, actor).save(
            command.model_copy(update={"external": True, "applications": [app, second]})
        )
    ).uid
    path = f"/rpc-api/platform/a2a/bots/{uid}"
    assert (await client.get(path + "/agent.json")).status_code == 401
    assert (await client.get(path + "/agent.json", headers=auth)).status_code == 401
    card = await client.get(path + "/agent.json", headers=access)
    assert card.status_code == 200 and card.json()["url"].endswith(path)
    params = {
        "id": "task1",
        "sessionId": "s1",
        "message": {"role": "user", "parts": [{"type": "text", "text": "业务测试"}]},
    }

    async def rpc(method, body, headers=access):
        response = await client.post(
            path,
            headers=headers,
            json={"jsonrpc": "2.0", "id": 1, "method": "tasks/" + method, "params": body},
        )
        assert response.status_code == 200, response.text
        return response.json()

    first, repeated = await asyncio.gather(rpc("send", params), rpc("send", params))
    assert first == repeated and first["result"]["status"]["state"] == "submitted", first
    assert "error" in await rpc("send", {**params, "sessionId": "s2"})
    assert "error" in await rpc("get", {"id": "task1"}, foreign)
    async with db.sessions() as session:
        run = (
            await session.scalars(
                select(Run)
                .join(Turn, Turn.run_id == Run.id)
                .where(Run.tenant_id == actor.tenant_id)
            )
        ).one()
    await worker.execute(run.uid)
    done = await rpc("get", {"id": "task1"})
    assert done["result"]["status"]["state"] == "completed", done
    assert "业务测试" in done["result"]["artifacts"][0]["parts"][0]["text"]
    rest = await client.post(path + "/tasks", headers=access, json={**params, "id": "task2"})
    assert rest.status_code == 200
    assert (await rpc("cancel", {"id": "task2"}))["result"]["status"]["state"] == "canceled"
    async with db.sessions() as session:
        assert (
            await session.scalar(
                select(func.count(Run.id)).where(
                    Run.tenant_id == actor.tenant_id, Run.status == RunStatus.CANCELLED
                )
            )
            == 1
        )
    assert (await client.get(path + "/tasks/task2", headers=access)).json()["status"][
        "state"
    ] == "canceled"

    assert (await rpc("send", {**params, "id": "task3"}))["result"]["status"][
        "state"
    ] == "submitted"
    async with db.sessions() as session:
        revoked = await session.scalar(
            select(Run.uid).where(Run.tenant_id == actor.tenant_id, Run.status == RunStatus.QUEUED)
        )
    # 历史 budgets 列不控制现有凭据，使用真实默认上限，最后两个请求争同一余量。
    for index in range(ApplicationLimits.DEFAULT_CONCURRENT - 1):
        result = await rpc("send", {**params, "id": f"parallel-{index}"}, foreign)
        assert result["result"]["status"]["state"] == "submitted"
    responses = await asyncio.gather(
        *(
            client.post(path + "/tasks", headers=foreign, json={**params, "id": new_id()})
            for _ in range(2)
        )
    )
    assert sorted(response.status_code for response in responses) == [200, 429]
    await Fleet(db, actor).save(command.model_copy(update={"revision": 1}), uid)
    await worker.execute(revoked)
    assert (await client.get(path + "/agent.json", headers=access)).status_code == 404
    async with db.sessions.begin() as session:
        assert (
            await session.scalar(select(Run.status).where(Run.uid == revoked)) == RunStatus.FAILED
        )
        application_id = await session.scalar(select(Application.id).where(Application.uid == app))
        bucket = await session.get(
            ApplicationRateBucket, f"application:{application_id}:api", with_for_update=True
        )
        bucket.tokens = 0
        bucket.updated_at = await database_now(session) + timedelta(minutes=1)
    assert (await client.get(path + "/agent.json", headers=access)).status_code == 429


async def test_home_can_repeat_and_revoke(env):
    db, actor, client, auth, worker, model, command = env
    fleet, tasks = Fleet(db, actor), Tasks(db, actor)
    uid = (await fleet.save(command)).uid
    for _ in range(2):
        turn = await tasks.send(uid, "home", Send(content="请确认", request_id=UUID(new_id())))
        await worker.execute(turn.uid)
        item = (await fleet.workspace(uid)).items[0]
        assert item.state == State.NEEDS
        await tasks.transition(
            uid, item.uid, Transition(revision=item.revision, state=State.CANCELED)
        )
    assert len((await fleet.workspace(uid)).items) == 2
    queued = await tasks.send(uid, "home", Send(content="你好", request_id=UUID(new_id())))
    await fleet.save(command.model_copy(update={"revision": 1, "enabled": False}), uid)
    await worker.execute(queued.uid)
    assert (await fleet.history(uid, "home")).turns[-1].status == RunStatus.FAILED


async def test_atomic_fanout_and_cycle(env):
    db, actor, client, auth, worker, model, command = env
    fleet, tasks, runs = Fleet(db, actor), Tasks(db, actor), RunService(db, db.settings)
    a = (await fleet.save(command)).uid
    b = (await fleet.save(command.model_copy(update={"name": "财务", "partners": [a]}))).uid
    await fleet.save(command.model_copy(update={"revision": 1, "partners": [b]}), a)
    initial = await tasks.send(a, "home", Send(content="并发核验", request_id=UUID(new_id())))
    claim = await runs.claim(initial.uid, kind="AGENT")
    assert claim
    collab = Collaboration(db)
    deliveries = [
        Delivery(
            bot=a,
            chat="home",
            key=new_id(),
            message=Delegate(target=UUID(b), kind="question", content="核对"),
            claim=claim,
        )
        for _ in range(6)
    ]
    answers = await asyncio.gather(
        *(collab.dispatch(call, actor) for call in deliveries), return_exceptions=True
    )
    rejected = [item for item in answers if isinstance(item, Exception)]
    assert (
        len(rejected) == 1
        and isinstance(rejected[0], DomainError)
        and rejected[0].code == "BOT_FANOUT"
    ), rejected
    async with db.sessions() as session:
        assert (
            await session.scalars(select(Chain.used).where(Chain.tenant_id == actor.tenant_id))
        ).one() == Limits.MESSAGES
    side = (await fleet.workspace(b)).chats[1]
    child = (await fleet.history(b, side.uid)).turns[0]
    reverse = Delegate(target=UUID(a), kind="handoff", content="循环")
    with pytest.raises(DomainError, match="等待回报"):
        await collab.dispatch(Delivery(bot=b, chat=side.uid, key=new_id(), message=reverse), actor)
    with pytest.raises(DomainError, match="等待回报"):
        await tasks.send(b, side.uid, Send(content="插队", request_id=UUID(new_id())))
    child_claim = await runs.claim(child.uid, kind="AGENT")
    assert child_claim
    with pytest.raises(DomainError, match="重复委派"):
        await collab.dispatch(
            Delivery(bot=b, chat=side.uid, key=new_id(), message=reverse, claim=child_claim), actor
        )
    async with db.sessions() as session:
        assert (
            await session.scalar(
                select(func.count(AuditRecord.id)).where(
                    AuditRecord.tenant_id == actor.tenant_id,
                    AuditRecord.action == "bot.dispatch.rejected",
                )
            )
            == 3
        )


async def test_remote_transport_and_receipt(env, monkeypatch):
    """替换 DNS 与底层 HTTP 传输，保留真实的固定 IP、密文、预留和出站检查。"""
    db, actor, client, auth, worker, model, command = env
    bot = (await Fleet(db, actor).save(command)).uid
    sent = []
    token = new_id()

    async def respond(self, request):
        assert request.url.host == "8.8.8.8"
        assert request.headers["host"] == "partner.example"
        assert request.extensions["sni_hostname"] == "partner.example"
        assert request.headers["authorization"] == "Bearer " + token
        sent.append(request.method)
        if request.method == "GET":
            value = {"name": "公开资料助手", "url": "https://partner.example/rpc"}
        else:
            payload = json.loads(await request.aread())
            assert payload["method"] == "tasks/send"
            assert payload["params"]["message"]["parts"] == [{"type": "text", "text": "公开数据"}]
            value = {
                "id": payload["id"],
                "jsonrpc": "2.0",
                "result": {"id": payload["params"]["id"], "status": {"state": "submitted"}},
            }
        return httpx.Response(200, stream=httpx.ByteStream(json.dumps(value).encode()))

    monkeypatch.setattr(remote, "validate_resolved_target", AsyncMock(return_value=("8.8.8.8",)))
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    gateway = remote.RemoteGateway(db)
    entry = await gateway.register(
        bot,
        remote.Register.model_validate(
            {"url": "https://partner.example/agent.json", "token": token}
        ),
        actor,
    )
    async with db.sessions() as session:
        stored = await session.scalar(select(Remote).where(Remote.uid == entry.uid))
        assert token not in stored.encrypted_token
    turn = await Tasks(db, actor).send(bot, "home", Send(content="开始", request_id=UUID(new_id())))
    claim = await RunService(db, db.settings).claim(turn.uid, kind="AGENT")
    assert claim
    message = remote.RemoteSend(target=UUID(entry.uid), content="公开数据")
    with pytest.raises(DomainError, match="凭据"):
        await gateway.invoke(
            claim, message.model_copy(update={"content": "api_key=demo"}), new_id()
        )
    key = new_id()
    response = await gateway.invoke(claim, message, key)
    assert response["status"] == {"state": "submitted"}
    with pytest.raises(DomainError, match="预留"):
        await gateway.invoke(claim, message, key)
    await gateway.disable(bot, UUID(entry.uid), actor)
    with pytest.raises(DomainError):
        await gateway.invoke(claim, message, new_id())
    assert sent == ["GET", "POST"]
