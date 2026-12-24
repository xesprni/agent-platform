"""隔离库验收完整角色链路。只替换模型网络传输，使用真实 SDK、应用凭据和会话。"""

import asyncio
import json
import os
from datetime import timedelta
from time import perf_counter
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
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import AgentProfile, AgentThread
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.purge import (
    AgentThreadPurgeService,
    PurgeState,
    PurgeThreadCommand,
)
from agent_platform.modules.agents.schemas import (
    AdoptProfileRevisionCommand,
    AgentConfig,
    CreateAgentCommand,
    CreateSkillCommand,
    ModelCapabilities,
    ModelConnectionCommand,
    ModelCredential,
    RequestModelSelection,
    SkillBinding,
    UpdateAgentCommand,
)
from agent_platform.modules.agents.steering import AgentSteeringService
from agent_platform.modules.agents.steering_contracts import SteerAgentCommand
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.applications.constants import ApplicationLimits
from agent_platform.modules.applications.models import Application, ApplicationRateBucket
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.bots import remote
from agent_platform.modules.bots.collaboration import Collaboration, Delivery
from agent_platform.modules.bots.fleet import Fleet
from agent_platform.modules.bots.items import Tasks
from agent_platform.modules.bots.models import (
    Bot,
    Chain,
    Chat,
    Item,
    Message,
    Remote,
    Turn,
)
from agent_platform.modules.bots.runtime import Fixed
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
from agent_platform.modules.bots.tools import build_tools
from agent_platform.modules.identity.access_bootstrap import AccessBootstrapService
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.policies.models import Policy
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


async def seed(database, settings, actor, *, internal=False):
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
        if internal:
            policy = Policy(
                uid=new_id(), tenant_id=actor.tenant_id, name="内部策略", scenario=new_id()
            )
            session.add(policy)
            await session.flush()
            config.basic.default_policy_id = policy.uid
            config.permissions.policy_ids = [policy.uid]
            skill = await AgentAssetService(session, settings).create_skill(
                CreateSkillCommand(name="仅内部", content="内部专用技能标记"), actor
            )
            config.skills = [SkillBinding(skill_id=skill["id"], revision=1)]
            config.tools.builtin = ["rules.list"]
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
    settings = Settings(
        bootstrap_tenant_id="bot-" + new_id(), public_base_url="https://public.example"
    )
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
    app.state.runtime = runtime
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


async def test_public(env, monkeypatch):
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

    private = await seed(db, db.settings, actor, internal=True)
    command = command.model_copy(update={"agent_uid": UUID(private)})
    app, access = await register()
    second, foreign = await register()
    uid = (
        await Fleet(db, actor).save(
            command.model_copy(update={"external": True, "applications": [app, second]})
        )
    ).uid
    path = f"/rpc-api/platform/a2a/bots/{uid}"
    unauthenticated = await client.get(path + "/agent.json")
    assert unauthenticated.status_code == 401
    assert "Bearer" in unauthenticated.headers["www-authenticate"]
    assert unauthenticated.headers["cache-control"] == "no-store"
    assert (await client.get(path + "/agent.json", headers=auth)).status_code == 401
    card = await client.get(
        path + "/agent.json", headers={**access, "Host": "host-injection.example"}
    )
    assert card.json().get("url") == "https://public.example" + path, card.status_code
    assert card.headers["cache-control"] == "no-store"
    for bad in (True, 1.2, 2**53, "x" * 129):
        res = await client.post(
            path,
            headers=access,
            json={"jsonrpc": "2.0", "id": bad, "method": "tasks/get", "params": {"id": "x"}},
        )
        assert res.json()["error"]["code"] == -32600
    res = await client.post(
        path, headers={**access, "Content-Type": "application/json"}, content='{"id":NaN}'
    )
    assert res.json()["error"]["code"] == -32700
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
        assert response.headers["cache-control"] == "no-store"
        return response.json()

    headers = {**access, "Content-Type": "application/json"}
    # 收紧应用预算而保留全局中间件，确保走到协议层的逐块限制。
    from agent_platform.modules.applications import access as application_access
    from agent_platform.modules.applications.schemas import ApplicationBudgets

    with monkeypatch.context() as patch:
        patch.setattr(
            application_access,
            "ApplicationBudgets",
            lambda: ApplicationBudgets(max_body_bytes=1024),
        )
        oversized = await client.post(path, headers=headers, content=b"x" * 1025)
    assert oversized.status_code == 413 and oversized.json()["error"]["code"] == "REQUEST_TOO_LARGE"
    assert oversized.headers["cache-control"] == "no-store"

    async def delayed():
        await asyncio.sleep(1)
        yield b"{}"

    with monkeypatch.context() as patch:
        patch.setattr(ApplicationLimits, "BODY_TIMEOUT_SECONDS", 0.05)
        slow = await client.post(path, headers=headers, content=delayed())
    assert slow.status_code == 408 and slow.json()["error"]["code"] == "REQUEST_BODY_TIMEOUT"
    assert slow.headers["cache-control"] == "no-store"
    from pydantic import SecretStr

    from agent_platform.modules.agents.grafana_mcp import GrafanaMCP
    from agent_platform.modules.runs.models import RunSnapshot

    with monkeypatch.context() as patch:
        patch.setattr(db.settings, "grafana_mcp_url", "https://internal.example/mcp")
        patch.setattr(db.settings, "grafana_mcp_token", SecretStr(new_id()))
        assert db.settings.grafana_mcp_enabled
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
    assert (
        run.bundle["skills"] == run.bundle["mcps"] == run.bundle["config"]["tools"]["builtin"] == []
    )
    async with db.sessions() as session:
        assert not await session.scalar(
            select(RunSnapshot.id).where(
                RunSnapshot.run_id == run.id, RunSnapshot.snapshot_key == GrafanaMCP.SNAPSHOT_KEY
            )
        )
    assert not run.inputs["policy_id"] and "policy_context" not in run.inputs
    assert not run.bundle["config"]["basic"]["default_policy_id"]
    await worker.execute(run.uid)
    assert "内部专用技能标记" not in model.seen
    done = await rpc("get", {"id": "task1"})
    assert done["result"]["status"]["state"] == "completed", done
    assert "业务测试" in done["result"]["artifacts"][0]["parts"][0]["text"]
    rest = await client.post(path + "/tasks", headers=access, json={**params, "id": "task2"})
    assert rest.status_code == 200 and rest.headers["cache-control"] == "no-store"
    denied = await client.get(path + "/tasks/task1", headers=foreign)
    assert (
        denied.status_code == 404
        and denied.headers["cache-control"] == "no-store"
        and "BOT_" not in denied.text
    )
    started = perf_counter()
    async with asyncio.timeout(90):
        for revision in range(1, 5):
            # 真实应用桶每分钟 120 次，按三次请求的补充时间分轮，轮内仍同时起跑。
            await asyncio.sleep(
                3 * ApplicationLimits.RATE_PERIOD_SECONDS / ApplicationLimits.DEFAULT_REQUESTS
            )
            updated = command.model_copy(
                update={"external": True, "applications": [app, second], "revision": revision}
            )
            outcomes = await asyncio.gather(
                Fleet(db, actor).save(updated, uid),
                *(client.get(path + "/tasks/task1", headers=access) for _ in range(3)),
            )
            assert all(
                response.status_code == 200 and response.json()["status"]["state"] == "completed"
                for response in outcomes[1:]
            )
    print(f"GET+save n=4 rounds=4 deadline=90 elapsed={perf_counter() - started:.3f}")
    assert (await rpc("cancel", {"id": "task2"}))["result"]["status"]["state"] == "canceled"
    repeated_cancel = await client.post(path + "/tasks/task2/cancel", headers=access)
    assert (
        repeated_cancel.status_code == 200
        and repeated_cancel.json()["status"]["state"] == "canceled"
    )
    assert repeated_cancel.headers["cache-control"] == "no-store"
    async with db.sessions.begin() as session:
        audit = list(
            await session.scalars(
                select(AuditRecord.application_id).where(
                    AuditRecord.tenant_id == actor.tenant_id,
                    AuditRecord.action.in_(["bot.external.accept", "bot.external.cancel"]),
                )
            )
        )
        assert len(audit) == 4 and set(audit) == {app}
        profile = await session.scalar(select(AgentProfile).where(AgentProfile.uid == private))
        profile.enabled = False
    disabled = await client.get(path + "/agent.json", headers=foreign)
    assert disabled.status_code == 403 and "AGENT_DISABLED" not in disabled.text
    async with db.sessions.begin() as session:
        profile = await session.scalar(select(AgentProfile).where(AgentProfile.uid == private))
        profile.enabled = True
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
    await Fleet(db, actor).save(
        command.model_copy(update={"revision": 5, "applications": [app]}), uid
    )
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
    limited = await client.get(path + "/agent.json", headers=access)
    assert (
        limited.status_code == 429
        and limited.headers["retry-after"]
        and limited.headers["cache-control"] == "no-store"
    )

    # 即使开放开关已关闭，归档仍须在管理权限下逐一终止原应用的在途运行。
    await Fleet(db, actor).archive(uid, 6)
    async with db.sessions() as session:
        assert (
            await session.scalar(
                select(func.count(Run.id)).where(
                    Run.tenant_id == actor.tenant_id, Run.status == RunStatus.CANCELLED
                )
            )
            == ApplicationLimits.DEFAULT_CONCURRENT + 1
        )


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
    async with db.sessions() as session:
        assert await session.scalar(
            select(AuditRecord.id).where(
                AuditRecord.tenant_id == actor.tenant_id,
                AuditRecord.action == "bot.remote.accepted",
            )
        )


async def test_managed_thread_cancel_and_recovery(env):
    db, actor, client, auth, worker, model, command = env
    fleet, tasks = Fleet(db, actor), Tasks(db, actor)
    owner = await persisted_actor(
        db, ActorFixtureOptions(tenant_id=actor.tenant_id, username="publisher", is_admin=True)
    )
    shared = await seed(db, db.settings, owner)
    uid = (await fleet.save(command.model_copy(update={"agent_uid": UUID(shared)}))).uid
    service = ConversationService(db, db.settings)
    first = await tasks.send(uid, "home", Send(content="请确认", request_id=UUID(new_id())))
    view = (await fleet.history(uid, "home")).turns[0]
    for attempt in (
        AgentSteeringService(db).accept(
            first.uid, SteerAgentCommand(content="补充", idempotency_key=new_id()), actor
        ),
        service.adopt_profile_revision(
            view.thread_uid,
            AdoptProfileRevisionCommand(
                expected_profile_revision=1, revision=2, reason="手动切换固定修订"
            ),
            actor,
        ),
        AgentThreadPurgeService(db).request(
            view.thread_uid, PurgeThreadCommand(confirmed=True, reason="清理已完成的线程"), actor
        ),
    ):
        with pytest.raises(DomainError) as denied:
            await attempt
        assert denied.value.code == "BOT_THREAD"
    await worker.execute(first.uid)
    assert (await fleet.workspace(uid)).items[0].state == State.NEEDS
    async with db.sessions.begin() as session:
        profile = await session.scalar(select(AgentProfile).where(AgentProfile.uid == shared))
        profile.visibility = "private"
    assert (await fleet.team()).bots[0].restricted
    result = await service.cancel(first.uid, actor)
    assert result["status"] == RunStatus.CANCELLED
    assert (await fleet.workspace(uid)).items[0].state == State.CANCELED
    async with db.sessions.begin() as session:
        thread = await session.scalar(select(AgentThread).where(AgentThread.uid == view.thread_uid))
        assert thread.active_run_id is None
        profile = await session.scalar(select(AgentProfile).where(AgentProfile.uid == shared))
        profile.visibility = "tenant"
        thread.purge_state = PurgeState.PURGING
    second = await tasks.send(uid, "home", Send(content="请确认", request_id=UUID(new_id())))
    assert (await fleet.history(uid, "home")).turns[-1].thread_uid != view.thread_uid
    await worker.execute(second.uid)
    item = (await fleet.workspace(uid)).items[0]
    await tasks.transition(
        uid, item.uid, Transition(revision=item.revision, state=State.ACTIVE, note="继续")
    )
    await worker.execute(second.uid)
    assert (await fleet.workspace(uid)).items[0].state == State.DONE


async def delegation_pair(db, actor, command):
    fleet = Fleet(db, actor)
    target = (await fleet.save(command.model_copy(update={"name": "核对"}))).uid
    source = (await fleet.save(command.model_copy(update={"partners": [target]}))).uid
    return source, target


def request(source, target, *, chat="home", claim=None):
    return Delivery(
        bot=source,
        chat=chat,
        key=new_id(),
        message=Delegate(target=UUID(target), kind="handoff", content="核对数据"),
        claim=claim,
    )


async def test_contention(env, monkeypatch):
    """同一 Run 并发调用两种工具，并同时推进独立会话、进度与消息回报。"""
    db, actor, client, auth, worker, model, command = env
    fleet, tasks, collab = Fleet(db, actor), Tasks(db, actor), Collaboration(db)
    first, second = await delegation_pair(db, actor, command)
    gateway = remote.RemoteGateway(db)

    async def fetch(url, token, body=None, *, before_send=None):
        if body is None:
            return {"name": "远端", "url": "https://partner.example/tasks"}
        await before_send()
        return {
            "jsonrpc": "2.0",
            "id": body["id"],
            "result": {"id": body["id"], "status": {"state": "submitted"}},
        }

    monkeypatch.setattr(gateway, "_fetch", fetch)
    endpoint = await gateway.register(
        first,
        remote.Register.model_validate({"url": "https://partner.example/card", "token": new_id()}),
        actor,
    )
    started = perf_counter()
    async with asyncio.timeout(120):
        for _ in range(4):
            source = await tasks.create(first, ChatInput(title="并发工具"))
            turn = await tasks.send(
                first, source.uid, Send(content="读取", request_id=UUID(new_id()))
            )
            claim = await RunService(db, db.settings).claim(turn.uid, kind="AGENT")
            assert claim
            sent = await asyncio.gather(
                collab.dispatch(request(first, second, chat=source.uid, claim=claim), actor),
                gateway.invoke(
                    claim,
                    remote.RemoteSend(target=UUID(endpoint.uid), content="公开消息"),
                    new_id(),
                ),
            )
            assert sent[1]["status"]["state"] == "submitted"
            async with db.sessions() as session:
                assert (
                    await session.scalar(
                        select(Chain.used)
                        .join(Turn, Turn.chain_id == Chain.id)
                        .where(Turn.run_id == claim.internal_id)
                    )
                ) == 4
            await ConversationService(db, db.settings).cancel(turn.uid, actor)
            assert not (await fleet.history(first, source.uid)).messages[0].pending
            child = (await fleet.workspace(second)).items[0]
            assert child.state == State.CANCELED
            assert (await fleet.history(second, child.chat_uid)).turns[
                0
            ].status == RunStatus.CANCELLED
    print(f"delegate+remote n=2 rounds=4 deadline=120 elapsed={perf_counter() - started:.3f}")
    started = perf_counter()
    async with asyncio.timeout(120):
        for _ in range(4):
            chat = await tasks.create(first, ChatInput(title="核验"))
            await collab.dispatch(request(first, second, chat=chat.uid), actor)
            child = (await fleet.workspace(second)).items[0]
            await worker.execute((await fleet.history(second, child.chat_uid)).turns[0].uid)
            await tasks.transition(
                second, child.uid, Transition(revision=child.revision, state=State.WAIT)
            )
            other = await tasks.create(first, ChatInput(title="独立"))
            await tasks.create(first, ChatInput(title="计划", done_means="确认"))
            plan = (await fleet.workspace(first)).items[0]
            await asyncio.gather(
                collab.reconcile(),
                collab.reconcile(),
                tasks.send(first, other.uid, Send(content="开始", request_id=UUID(new_id()))),
                tasks.transition(
                    first, plan.uid, Transition(revision=plan.revision, state=State.ACTIVE)
                ),
                fleet.memory(first, MemoryInput(topic="并发", content="记录")),
                fleet.memory(second, MemoryInput(topic="并发", content="记录")),
            )
            assert (await fleet.workspace(second)).items[0].state == State.DONE
            assert [msg.kind for msg in (await fleet.history(first, chat.uid)).messages] == [
                "handoff",
                "reply",
            ]
    print(
        f"reconcile+send+transition+memory n=6 rounds=4 deadline=120 elapsed={perf_counter() - started:.3f}"
    )


async def test_poison_fairness_and_archive(env, monkeypatch):
    """用真实完成结果扩展同租户积压，验证另一租户首轮可见与永久失败落盘。"""
    from agent_platform.modules.bots.models import Message

    db, actor, client, auth, worker, model, command = env
    other = await persisted_actor(
        db, ActorFixtureOptions(tenant_id=new_id(), is_admin=True, password_hash="fixture")
    )
    async with db.sessions.begin() as session:
        await AccessBootstrapService(session).ensure_admin(
            await session.get(Identity, other.internal_id)
        )
    foreign = command.model_copy(update={"agent_uid": UUID(await seed(db, db.settings, other))})
    collab = Collaboration(db)

    async def completed(user, settings):
        sender, target = await delegation_pair(db, user, settings)
        fleet = Fleet(db, user)
        msg = await collab.dispatch(request(sender, target), user)
        child = (await fleet.workspace(target)).items[0]
        await worker.execute((await fleet.history(target, child.chat_uid)).turns[0].uid)
        return sender, msg.uid

    _, bad = await completed(other, foreign)
    async with db.sessions.begin() as session:
        row = await session.scalar(select(Message).where(Message.uid == bad))
        profile = await session.scalar(
            select(AgentProfile).where(AgentProfile.uid == str(foreign.agent_uid))
        )
        profile.enabled = False
        for _ in range(40):
            session.add(
                Message(
                    tenant_id=row.tenant_id,
                    source_chat_id=row.source_chat_id,
                    target_chat_id=row.target_chat_id,
                    request_key=new_id(),
                    kind=row.kind,
                    content=row.content,
                    chain_id=row.chain_id,
                    path=row.path,
                    hop_depth=1,
                    pending=True,
                )
            )
    valid, _ = await completed(actor, command)
    order = []
    actual = collab._deliver

    async def counted(identifier, owner):
        order.append(owner)
        await actual(identifier, owner)

    monkeypatch.setattr(collab, "_deliver", counted)
    started = perf_counter()
    async with asyncio.timeout(120):
        await collab.reconcile()
    assert order.index(actor.internal_id) <= 1
    assert (await Fleet(db, actor).history(valid, "home")).messages[-1].kind == "reply"
    async with db.sessions() as session:
        assert (
            await session.scalar(
                select(func.count(Message.id)).where(
                    Message.tenant_id == other.tenant_id, Message.pending.is_(True)
                )
            )
            == 0
        )
        assert (
            await session.scalar(
                select(func.count(AuditRecord.id)).where(
                    AuditRecord.tenant_id == other.tenant_id,
                    AuditRecord.action == "bot.reply.rejected",
                )
            )
            == 41
        )
    print(
        f"poison=41 healthy_rank={order.index(actor.internal_id) + 1} deadline=120 elapsed={perf_counter() - started:.3f}"
    )
    started = perf_counter()
    fleet = Fleet(db, actor)
    b, c = await delegation_pair(db, actor, command)
    a = (await fleet.save(command.model_copy(update={"partners": [b]}))).uid
    model.target = c
    await collab.dispatch(
        Delivery(
            bot=a,
            chat="home",
            key=new_id(),
            message=Delegate(target=UUID(b), kind="question", content="请委派"),
        ),
        actor,
    )
    child = (await fleet.workspace(b)).items[0]
    await worker.execute((await fleet.history(b, child.chat_uid)).turns[0].uid)
    assert (await fleet.history(b, child.chat_uid)).messages[-1].pending
    await fleet.archive(c, 1)
    assert not (await fleet.history(b, child.chat_uid)).messages[-1].pending
    await collab.reconcile()
    assert (await fleet.history(a, "home")).messages[-1].kind == "reply"
    with pytest.raises(DomainError) as denied:
        await fleet.save(command.model_copy(update={"partners": [c], "revision": 1}), b)
    assert denied.value.code == "BOT_PARTNER_INVALID"
    print(f"archive A-B-C elapsed={perf_counter() - started:.3f}")


async def test_limits_and_windows(env):
    """大量会话与高频进展不会挤掉低频任务自己的时间线。"""
    from agent_platform.modules.bots.models import Bot, Item, ItemEvent, Memory, Remote

    db, actor, client, auth, worker, model, command = env
    fleet, tasks = Fleet(db, actor), Tasks(db, actor)
    uid = (await fleet.save(command)).uid
    old = await tasks.create(uid, ChatInput(title="旧任务", done_means="确认"))
    await tasks.create(uid, ChatInput(title="高频任务", done_means="核对"))
    async with db.sessions.begin() as session:
        bot = await session.scalar(select(Bot).where(Bot.uid == uid))
        hot = await session.scalar(
            select(Item).where(Item.bot_id == bot.id).order_by(Item.id.desc()).limit(1)
        )
        for _ in range(101):
            session.add(
                Chat(bot_id=bot.id, tenant_id=actor.tenant_id, title="普通对话", scope_key=new_id())
            )
            session.add(
                ItemEvent(
                    item_id=hot.id,
                    tenant_id=actor.tenant_id,
                    actor_id=actor.internal_id,
                    state=hot.state,
                    note="进度",
                )
            )
        for _ in range(100):
            session.add(
                Memory(
                    bot_id=bot.id,
                    tenant_id=actor.tenant_id,
                    topic="偏好",
                    source="手动",
                    active=True,
                    content="核对",
                )
            )
            session.add(
                Remote(
                    bot_id=bot.id,
                    tenant_id=actor.tenant_id,
                    name="测试",
                    card_url="https://partner.example",
                    endpoint="https://partner.example",
                    encrypted_token="test",
                )
            )
    view = await fleet.workspace(uid)
    assert view.chats_truncated and old.uid not in {c.uid for c in view.chats}
    assert view.items[0].events_truncated and len(view.items[0].events) == Limits.EVENTS
    assert view.items[1].events == ["旧任务"]
    assert (await fleet.history(uid, old.uid)).chat.uid == old.uid
    with pytest.raises(DomainError, match="100 条记忆"):
        await fleet.memory(uid, MemoryInput(topic="偏好", content="公开"))
    gateway = remote.RemoteGateway(db)
    gateway._fetch = AsyncMock(return_value={"name": "测试", "url": "https://partner.example"})
    with pytest.raises(DomainError, match="100 个启用"):
        await gateway.register(
            uid,
            remote.Register.model_validate({"url": "https://partner.example", "token": new_id()}),
            actor,
        )


async def test_remote_outcomes_and_revocation(env, monkeypatch):
    """解密失败不扣额度。发送后的超时、拒绝与停用身份都要保留原结果。"""
    from agent_platform.modules.runs.models import RunSnapshot

    db, actor, client, auth, worker, model, command = env
    bot = (await Fleet(db, actor).save(command)).uid
    gateway = remote.RemoteGateway(db)

    async def fetch(url, token, body=None, *, before_send=None):
        if body is None:
            return {"name": "远端", "url": "https://partner.example/tasks"}
        await before_send()
        if body["params"]["message"]["parts"][0]["text"] == "拒绝":
            return {"id": body["id"], "jsonrpc": "2.0", "error": {"code": -32602}}
        async with db.sessions.begin() as session:
            owner = await session.get(Identity, actor.internal_id)
            owner.enabled = False
        raise DomainError("BOT_REMOTE", "远端断线", 502)

    monkeypatch.setattr(gateway, "_fetch", fetch)
    entry = await gateway.register(
        bot,
        remote.Register.model_validate({"url": "https://partner.example/card", "token": new_id()}),
        actor,
    )
    turn = await Tasks(db, actor).send(bot, "home", Send(content="开始", request_id=UUID(new_id())))
    claim = await RunService(db, db.settings).claim(turn.uid, kind="AGENT")
    message = remote.RemoteSend(target=UUID(entry.uid), content="拒绝")
    async with db.sessions.begin() as session:
        stored = await session.scalar(select(Remote).where(Remote.uid == entry.uid))
        encrypted = stored.encrypted_token
        stored.encrypted_token = "broken"
    with pytest.raises(DomainError) as denied:
        await gateway.invoke(claim, message, new_id())
    assert denied.value.code == "BOT_TOKEN"
    async with db.sessions.begin() as session:
        stored = await session.scalar(select(Remote).where(Remote.uid == entry.uid))
        stored.encrypted_token = encrypted
        assert not await session.scalar(
            select(RunSnapshot.id).where(
                RunSnapshot.run_id == claim.internal_id,
                RunSnapshot.snapshot_key.like("bot:remote:%"),
            )
        )
        assert (
            await session.scalar(select(Chain.used).where(Chain.tenant_id == actor.tenant_id)) == 0
        )
    with pytest.raises(DomainError) as rejected:
        await gateway.invoke(claim, message, new_id())
    assert rejected.value.code == "BOT_REMOTE_REFUSED"
    with pytest.raises(DomainError) as unknown:
        await gateway.invoke(claim, message.model_copy(update={"content": "未知"}), new_id())
    assert unknown.value.code == "BOT_REMOTE"
    async with db.sessions() as session:
        actions = list(
            await session.scalars(
                select(AuditRecord.action).where(
                    AuditRecord.tenant_id == actor.tenant_id,
                    AuditRecord.action.like("bot.remote.%"),
                )
            )
        )
        assert (
            actions.count("bot.remote.rejected") == 2 and actions.count("bot.remote.unknown") == 1
        )
        assert actions.count("bot.remote.reserve") == 2


async def test_retry_budget_and_cancellation_metrics(env, monkeypatch):
    """重试窗口持久化且有界；提交前不可发出取消指标。"""
    from unittest.mock import Mock

    from agent_platform.modules.bots.models import Message

    db, actor, client, auth, worker, model, command = env
    fleet = Fleet(db, actor)
    source, target = await delegation_pair(db, actor, command)
    collab = Collaboration(db)
    msg = await collab.dispatch(request(source, target), actor)
    child = (await fleet.workspace(target)).items[0]
    await worker.execute((await fleet.history(target, child.chat_uid)).turns[0].uid)
    attempted = AsyncMock(side_effect=DomainError("THREAD_BUSY", "暂忙", 409))
    monkeypatch.setattr(collab, "_deliver", attempted)
    for attempt in range(1, Limits.RETRIES + 1):
        await collab.reconcile()
        await collab.reconcile()
        assert attempted.await_count == attempt
        async with db.sessions.begin() as session:
            row = await session.scalar(select(Message).where(Message.uid == msg.uid))
            assert row.failures == attempt and row.pending == (attempt < Limits.RETRIES)
            if row.pending:
                assert row.retry_at > await database_now(session)
                row.retry_at = await database_now(session) - timedelta(seconds=1)
    metrics = Mock()
    runs = RunService(db, db.settings, metrics=metrics)
    turn = await Tasks(db, actor).send(
        source, "home", Send(content="检查", request_id=UUID(new_id()))
    )
    async with db.sessions() as session:
        await runs.cancel(turn.uid, actor, transaction=session)
        metrics.observe.assert_not_called()
        await session.rollback()
        await session.commit()
        metrics.observe.assert_not_called()
    async with db.sessions.begin() as session:
        await runs.cancel(turn.uid, actor, transaction=session)
        metrics.observe.assert_not_called()
    assert metrics.observe.called


async def test_reconcile_during_role_write(env):
    """单独占用发起角色，首轮候选仍应等待它并交付，不能把它当作不存在。"""
    from agent_platform.modules.bots.models import Bot

    db, actor, client, auth, worker, model, command = env
    fleet = Fleet(db, actor)
    source, target = await delegation_pair(db, actor, command)
    collab = Collaboration(db)
    await collab.dispatch(request(source, target), actor)
    child = (await fleet.workspace(target)).items[0]
    await worker.execute((await fleet.history(target, child.chat_uid)).turns[0].uid)
    async with asyncio.timeout(30):
        async with db.sessions.begin() as session:
            key = await session.scalar(select(Bot.id).where(Bot.uid == source))
            await session.get(Bot, key, with_for_update=True)
            running = asyncio.create_task(collab.reconcile())
            # 为扫描提供有界的竞争窗口，不依赖数据库锁等待超时。
            await asyncio.sleep(0.3)
        await running
    history = await fleet.history(source, "home")
    assert [message.kind for message in history.messages] == ["handoff", "reply"]
    assert (await fleet.workspace(target)).items[0].state == State.DONE


async def test_partner_snapshot_under_write_lock(env):
    """伙伴 B 一直持写锁时，A 的发言和来自 C 的回报都不能丢失对 B 的授权快照。"""
    db, actor, client, auth, worker, model, command = env
    fleet, tasks = Fleet(db, actor), Tasks(db, actor)
    a, b = await delegation_pair(db, actor, command)
    c = (await fleet.save(command.model_copy(update={"name": "回报方"}))).uid
    collab = Collaboration(db)
    runs = RunService(db, db.settings)

    async def snapshot(uid, expected):
        claim = await runs.claim(uid, kind="AGENT")
        fixed = Fixed.model_validate(claim.bundle[Limits.SNAPSHOT])
        assert fixed.partners == expected
        assert Limits.DELEGATE in {tool.name for tool in build_tools(db, claim, fixed)}
        assert b in fixed.prompt
        return claim

    started = perf_counter()
    async with asyncio.timeout(30):
        async with db.sessions.begin() as session:
            key = await session.scalar(select(Bot.id).where(Bot.uid == b))
            locked = await session.get(Bot, key, with_for_update=True)
            locked.name = "并发编辑"
            await session.flush()
            first = await tasks.send(a, "home", Send(content="开始", request_id=UUID(new_id())))
        initial = await snapshot(first.uid, [b])
        # 授权快照不会赋予执行权。禁用后须锁内拒绝。
        await fleet.save(command.model_copy(update={"revision": 1, "enabled": False}), b)
        with pytest.raises(DomainError) as denied:
            await collab.dispatch(request(a, b, claim=initial))
        assert denied.value.code == "BOT_DISABLED"
        await ConversationService(db, db.settings).cancel(first.uid, actor)
        await fleet.save(command.model_copy(update={"revision": 2}), b)
        await fleet.save(command.model_copy(update={"revision": 1, "partners": [b, c]}), a)
        chat = (await tasks.create(a, ChatInput(title="汇总"))).uid
        await collab.dispatch(request(a, c, chat=chat), actor)
        child = (await fleet.workspace(c)).items[0]
        await worker.execute((await fleet.history(c, child.chat_uid)).turns[0].uid)
        async with db.sessions.begin() as session:
            locked = await session.get(Bot, key, with_for_update=True)
            locked.name = "再次编辑"
            await session.flush()
            await collab.reconcile()
        wake = (await fleet.history(a, chat)).turns[-1]
        resumed = await snapshot(wake.uid, [b, c])
        await fleet.archive(b, 3)
        with pytest.raises(DomainError) as archived:
            await collab.dispatch(request(a, b, chat=chat, claim=resumed))
        assert archived.value.status_code == 404
        await ConversationService(db, db.settings).cancel(wake.uid, actor)
    print(
        f"partner-write n=2 rounds=2 deadline=30 send=1 wake=1 tools=2 revoked=2 elapsed={perf_counter() - started:.3f}"
    )


@pytest.mark.parametrize("legacy", [False, True])
async def test_planned_direct_handoff_and_decide(env, legacy):
    """直接委派后可在回报轮询问用户，并恢复同一批次。兼容旧版已派发但仍在计划的任务。"""
    db, actor, client, auth, worker, model, command = env
    fleet, tasks, collab = Fleet(db, actor), Tasks(db, actor), Collaboration(db)
    target = (await fleet.save(command.model_copy(update={"name": "请确认"}))).uid
    source = (await fleet.save(command.model_copy(update={"partners": [target]}))).uid
    chat = (await tasks.create(source, ChatInput(title="制定计划", done_means="经本人核可"))).uid
    plan = (await fleet.workspace(source)).items[0]
    assert plan.state == State.PLANNED
    await collab.dispatch(request(source, target, chat=chat), actor)
    assert (await fleet.workspace(source)).items[0].state == State.ACTIVE
    if legacy:
        async with db.sessions.begin() as session:
            row = await session.scalar(select(Item).where(Item.uid == plan.uid))
            row.state = State.PLANNED
    child = (await fleet.workspace(target)).items[0]
    await worker.execute((await fleet.history(target, child.chat_uid)).turns[0].uid)
    await collab.reconcile()
    assert (await fleet.workspace(source)).items[0].state == State.ACTIVE
    wake = (await fleet.history(source, chat)).turns[-1]
    await worker.execute(wake.uid)
    question = (await fleet.workspace(source)).items[0]
    assert question.uid == plan.uid and question.state == State.NEEDS
    await tasks.transition(
        source, plan.uid, Transition(revision=question.revision, state=State.ACTIVE, note="暂缓")
    )
    await worker.execute(wake.uid)
    result = (await fleet.history(source, chat)).turns[-1]
    assert (
        result.uid == wake.uid and result.status == RunStatus.SUCCEEDED and "暂缓" in result.output
    )
    print(f"planned legacy={legacy} active->needs_you->in_progress resumed=1")


async def test_archive_branches_and_legacy_owner(env):
    """一次归档多根，覆盖待决、排队、多个子节点、嵌套和其他身份越权。"""
    db, actor, client, auth, worker, model, command = env
    fleet, tasks, collab = Fleet(db, actor), Tasks(db, actor), Collaboration(db)
    b, c = await delegation_pair(db, actor, command)
    a = (await fleet.save(command.model_copy(update={"partners": [b]}))).uid
    chat = (await tasks.create(a, ChatInput(title="多项委派", done_means="交付"))).uid
    queued = await tasks.send(a, chat, Send(content="开始", request_id=UUID(new_id())))
    paused = await tasks.send(a, "home", Send(content="请确认", request_id=UUID(new_id())))
    await worker.execute(paused.uid)
    assert (await fleet.history(a, "home")).turns[-1].status == RunStatus.WAITING_APPROVAL
    model.target = c
    for prompt in ("请委派", "请确认"):
        await collab.dispatch(
            Delivery(
                bot=a,
                chat=chat,
                key=new_id(),
                message=Delegate(target=UUID(b), kind="handoff", content=prompt),
            ),
            actor,
        )
        child = (await fleet.workspace(b)).items[0]
        await worker.execute((await fleet.history(b, child.chat_uid)).turns[0].uid)
    assert {item.state for item in (await fleet.workspace(b)).items} == {State.ACTIVE, State.NEEDS}
    assert (await fleet.workspace(c)).items[0].state == State.ACTIVE
    with pytest.raises(DomainError) as stale:
        await fleet.archive(a, 2)
    assert stale.value.code == "BOT_CONFLICT"
    started = perf_counter()
    async with asyncio.timeout(30):
        await fleet.archive(a, 1)
    async with db.sessions() as session:
        states = list(
            await session.scalars(select(Item.state).where(Item.tenant_id == actor.tenant_id))
        )
        assert len(states) == 5 and set(states) == {State.CANCELED}
        outcomes = dict(
            (
                await session.execute(
                    select(Run.uid, Run.status).where(Run.tenant_id == actor.tenant_id)
                )
            ).all()
        )
        assert outcomes[queued.uid] == outcomes[paused.uid] == RunStatus.CANCELLED
        assert list(outcomes.values()).count(RunStatus.CANCELLED) == 4
        assert list(outcomes.values()).count(RunStatus.SUCCEEDED) == 1
        assert not await session.scalar(
            select(Message.id).where(
                Message.tenant_id == actor.tenant_id, Message.pending.is_(True)
            )
        )
        assert not await session.scalar(
            select(AgentThread.id).where(
                AgentThread.tenant_id == actor.tenant_id, AgentThread.active_run_id.is_not(None)
            )
        )
        assert (
            await session.scalar(
                select(func.count(AuditRecord.id)).where(
                    AuditRecord.tenant_id == actor.tenant_id,
                    AuditRecord.action == "bot.reply.rejected",
                )
            )
            == 3
        )
    print(
        f"archive roots=2 edges=3 canceled_runs=4 canceled_items=5 elapsed={perf_counter() - started:.3f}"
    )
    # 模拟旧版归档留下的排队运行，仅原发起人可取消。
    orphan = await tasks.send(c, "home", Send(content="存量", request_id=UUID(new_id())))
    async with db.sessions.begin() as session:
        role = await session.scalar(select(Bot).where(Bot.uid == c))
        role.archived = True
        role.enabled = False
    service = ConversationService(db, db.settings)
    other = await persisted_actor(
        db, ActorFixtureOptions(tenant_id=actor.tenant_id, username="other-owner", is_admin=True)
    )
    with pytest.raises(DomainError) as denied:
        await service.cancel(orphan.uid, other)
    assert denied.value.status_code == 404
    assert (await service.cancel(orphan.uid, actor))["status"] == RunStatus.CANCELLED


async def test_archive_with_unrelated_pending_lock(env):
    """另一个租户仍持有消息写锁时完成本租户归档，且不关闭对方的委派。"""
    db, actor, client, auth, worker, model, command = env
    other = await persisted_actor(
        db, ActorFixtureOptions(tenant_id=new_id(), is_admin=True, password_hash="fixture")
    )
    async with db.sessions.begin() as session:
        await AccessBootstrapService(session).ensure_admin(
            await session.get(Identity, other.internal_id)
        )
    foreign = command.model_copy(update={"agent_uid": UUID(await seed(db, db.settings, other))})
    x, y = await delegation_pair(db, other, foreign)
    a, b = await delegation_pair(db, actor, command)
    collab = Collaboration(db)
    pending = await collab.dispatch(request(x, y), other)
    await collab.dispatch(request(a, b), actor)
    started = perf_counter()
    async with asyncio.timeout(15):
        async with db.sessions.begin() as session:
            key = await session.scalar(select(Message.id).where(Message.uid == pending.uid))
            held = await session.get(Message, key, with_for_update=True)
            assert held.pending
            await Fleet(db, actor).archive(a, 1)
    async with db.sessions() as session:
        assert (await session.get(Message, key)).pending
        assert not await session.scalar(
            select(Message.id).where(
                Message.tenant_id == actor.tenant_id, Message.pending.is_(True)
            )
        )
    print(f"archive+foreign X-lock n=2 deadline=15 elapsed={perf_counter() - started:.3f}")
    await Fleet(db, other).archive(x, 1)


async def test_cancel_during_outbound_audit(env, monkeypatch):
    """真实取消信号和发送后非业务异常都要单独落库，审计不可保存异常原文。"""
    db, actor, client, auth, worker, model, command = env
    bot = (await Fleet(db, actor).save(command)).uid
    turn = await Tasks(db, actor).send(bot, "home", Send(content="开始", request_id=UUID(new_id())))
    claim = await RunService(db, db.settings).claim(turn.uid, kind="AGENT")
    gateway = remote.RemoteGateway(db)
    message = remote.RemoteSend(target=UUID(new_id()), content="摘要")
    entered = asyncio.Event()

    async def submit(claim, command, key, attempt):
        attempt.sending = key != "before"
        if key == "cancel":
            entered.set()
            await asyncio.Event().wait()
        raise RuntimeError("不应落库的错误正文")

    monkeypatch.setattr(gateway, "_submit", submit)
    for key in ("before", "after"):
        with pytest.raises(RuntimeError):
            await gateway.invoke(claim, message, key)
    async with asyncio.timeout(10):
        task = asyncio.create_task(gateway.invoke(claim, message, "cancel"))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    async with db.sessions() as session:
        records = list(
            await session.scalars(
                select(AuditRecord)
                .where(
                    AuditRecord.tenant_id == actor.tenant_id,
                    AuditRecord.action.like("bot.remote.%"),
                )
                .order_by(AuditRecord.id)
            )
        )
        assert [r.action for r in records] == [
            "bot.remote.rejected",
            "bot.remote.unknown",
            "bot.remote.unknown",
        ]
        assert all("不应落库" not in str(r.payload) for r in records)
    await ConversationService(db, db.settings).cancel(turn.uid, actor)
