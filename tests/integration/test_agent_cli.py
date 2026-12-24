"""真实应用库、Agent 受理与 Deep Agents 图，仅替换 Podman 进程。"""

import asyncio
import json

import httpx
import pytest
from runtime_fixtures import human_access_token
from sqlalchemy import select

from agent_platform.adapters.agent_cli.process import Invocation
from agent_platform.adapters.agent_cli.runtime import CliRuntime
from agent_platform.api.app import create_app
from agent_platform.bootstrap.database import utcnow
from agent_platform.modules.agent_cli.contracts import (
    CliConnect,
    CliDeployment,
    CliId,
    CliRelease,
    CliRevision,
    CliState,
    CliToggle,
    CliUpgrade,
)
from agent_platform.modules.agent_cli.service import CliService
from agent_platform.modules.agents.assets import AgentAssetService, AssetKinds
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import AgentAsset, AgentAssetRevision
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    CreateThreadCommand,
    ModelCatalogQuery,
    SendMessageCommand,
    UpdateAgentCommand,
)
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.identity.access_models import TenantSecurityPolicy
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.passwords import PasswordAuthenticator
from agent_platform.modules.identity.schemas import HumanPermissions, Permission
from agent_platform.modules.identity.service import IdentityService
from agent_platform.modules.identity.session_models import AuthSession
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration
pytest_plugins = ("test_agent_worker",)


class IsolatedCli:
    """记录实际被选择的镜像版本，拒绝泄漏到调用参数的测试用凭据。"""

    def __init__(self) -> None:
        self.calls: list[Invocation] = []
        self.fail = False

    async def run(self, call: Invocation) -> str:
        self.calls.append(call)
        if not call.prompt:
            return f"codex-cli {call.release.version}"
        assert call.key == "temporary-key"
        assert "temporary-key" not in repr(call)
        if self.fail:
            raise DomainError("CLI_AUTH", "未登录")
        return "已收到" if "第一轮".encode() in call.prompt else "OK"


@pytest.fixture
async def credentials(environment):
    """人工写入使用测试租户真实的完整 MFA 会话，生产入口与测试共用实时复查。"""
    database, settings, _, _, actor = environment
    settings.bootstrap_tenant_id = actor.tenant_id
    settings.local_dev_skip_mfa = False
    token = await human_access_token(database, settings, actor)
    async with database.sessions() as session:
        current = await IdentityService(session, settings).authenticate(token)
    return token, current


@pytest.fixture
async def connected(environment, credentials):
    database, settings, runtime, _, _ = environment
    _, actor = credentials
    first = CliRelease(version="1.9.1", image_id="1" * 64)
    settings.agent_cli = CliDeployment(releases={CliId.CODEX: [first]})
    process = IsolatedCli()
    runtime.cli = CliRuntime(settings.agent_cli, process=process)
    command = CliConnect.model_validate(
        dict(
            cli="codex",
            name="测试 CLI",
            model_id="gpt-5.4",
            api_key="temporary-key",
            version=first.version,
        )
    )
    async with database.sessions() as session:
        receipt = await CliService(session, settings, runtime.cli).connect(command, actor)
        assert "temporary-key" not in receipt.model_dump_json()
        profile = await AgentProfileService(session, settings).publish(receipt.profile_id, 1, actor)
        assert profile["dependency_bindings"]["model_revision"] == 1
        assert profile["visibility"] == "private"
        assert profile["config"]["model"]["max_tokens"] == 160_000
        assert profile["config"]["model"]["retry"]["max_retries"] == 0
    settings.agent_cli.releases[CliId.CODEX].append(CliRelease(version="1.10.0", image_id="2" * 64))
    return receipt, process, actor


async def test_cli_upgrade_preserves_snapshot_and_real_worker(environment, connected):
    database, settings, runtime, persistence, actor = environment
    receipt, process, actor = connected
    identifier = receipt.connection.id
    async with database.sessions() as session:
        service = CliService(session, settings, runtime.cli)
        assert (await service.connections(actor, 0, 10)).total == 1
        assets = AgentAssetService(session, settings)
        assert (await assets.list(AssetKinds.MODEL, actor, 0, 10))["total"] == 0
        assert (await assets.model_catalog(identifier, ModelCatalogQuery(), actor))[
            "provider"
        ] == "cli"
        latest = await service.check(identifier, CliRevision(expected_revision=1), actor)
        assert latest.update_available and latest.target_version == "1.10.0"
        steps = [
            step
            async for step in service.upgrade(
                identifier,
                CliUpgrade(expected_revision=1, target_version=latest.target_version),
                actor,
            )
        ]
        assert len(steps) == 4
        upgraded = steps[-1].receipt
        assert upgraded.state == CliState.AVAILABLE and upgraded.connection.revision == 2
        history = (
            await session.scalars(
                select(AgentAssetRevision)
                .join(AgentAsset, AgentAsset.id == AgentAssetRevision.asset_id)
                .where(AgentAsset.uid == identifier)
                .order_by(AgentAssetRevision.revision)
            )
        ).all()
        assert [item.config["binding"]["release"]["version"] for item in history] == [
            "1.9.1",
            "1.10.0",
        ]
        assert all("temporary-key" not in str(item.config) for item in history)

    conversations = ConversationService(database, settings)
    thread = await conversations.create(CreateThreadCommand(profile_id=receipt.profile_id), actor)
    accepted = await conversations.send(
        thread["id"], SendMessageCommand(content="第一轮", idempotency_key="cli"), actor
    )
    await AgentWorker(database, settings, runtime, persistence).execute(accepted["id"])
    run = await conversations.get_run(accepted["id"], actor)
    assert run["status"] == "SUCCEEDED", run
    assert run["result"]["content"] == "已收到"
    assert process.calls[-1].release.version == "1.9.1"
    assert all(
        tool not in process.calls[-1].prompt for tool in (b"read_file", b"write_file", b"edit_file")
    )
    assert "temporary-key" not in str(run)

    # 显式创建下一版并发布后，新会话才真正切到已升级的镜像。
    async with database.sessions() as session:
        profiles = AgentProfileService(session, settings)
        previous = await profiles.describe(await profiles.get(receipt.profile_id, actor))
        assert "r1" in previous["dependency_notice"] and "r2" in previous["dependency_notice"]
        update = UpdateAgentCommand.model_validate(
            {"expected_revision": 1, "config": previous["config"]}
        )
        await profiles.update(receipt.profile_id, update, actor)
        new_profile = await profiles.publish(receipt.profile_id, 2, actor)
        assert new_profile["dependency_bindings"]["model_revision"] == 2
    new_thread = await conversations.create(
        CreateThreadCommand(profile_id=receipt.profile_id), actor
    )
    accepted = await conversations.send(
        new_thread["id"], SendMessageCommand(content="第一轮", idempotency_key="cli-new"), actor
    )
    await AgentWorker(database, settings, runtime, persistence).execute(accepted["id"])
    assert (await conversations.get_run(accepted["id"], actor))["status"] == "SUCCEEDED"
    assert process.calls[-1].release.version == "1.10.0"


async def test_cli_failure_concurrency_and_tenant(environment, connected):
    database, settings, runtime, _, actor = environment
    receipt, process, actor = connected
    identifier = receipt.connection.id
    command = CliUpgrade(expected_revision=1, target_version="1.10.0")
    async with database.sessions() as session:
        service = CliService(session, settings, runtime.cli)
        with pytest.raises(DomainError, match="资产不存在"):
            await service.check(
                identifier, command, actor.model_copy(update={"tenant_id": "other"})
            )
        process.fail = True
        with pytest.raises(DomainError, match="未提交"):
            async for _ in service.upgrade(identifier, command, actor):
                pass
        assert (await service.connections(actor, 0, 10)).items[0].revision == 1
        process.fail = False

    async def upgrade():
        async with database.sessions() as session:
            return [
                step
                async for step in CliService(session, settings, runtime.cli).upgrade(
                    identifier, command, actor
                )
            ]

    results = await asyncio.gather(upgrade(), upgrade(), return_exceptions=True)
    assert sum(isinstance(result, DomainError) for result in results) == 1
    async with database.sessions() as session:
        service = CliService(session, settings, runtime.cli)
        stopped = await service.toggle(
            identifier, CliToggle(expected_revision=2, enabled=False), actor
        )
        assert stopped.revision == 3 and not stopped.enabled
        with pytest.raises(DomainError, match="启用"):
            await service.verify(identifier, CliRevision(expected_revision=3), actor)


async def test_cli_stream_disconnect_and_post_commit_failure(environment, connected):
    """预检期间断开可安全释放名额。已提交后的版本异常必须报告新修订。"""
    database, settings, runtime, _, actor = environment
    receipt, process, actor = connected
    identifier = receipt.connection.id
    command = CliUpgrade(expected_revision=1, target_version="1.10.0")
    async with database.sessions() as session:
        service = CliService(session, settings, runtime.cli)
        stream = service.upgrade(identifier, command, actor)
        assert "验证目标" in (await anext(stream)).message
        with pytest.raises(DomainError, match="正在更新"):
            await anext(service.upgrade(identifier.replace("-", ""), command, actor))
        await stream.aclose()
        with pytest.raises(DomainError, match="已变化"):
            await anext(
                service.upgrade(
                    identifier, CliUpgrade(expected_revision=1, target_version="2.0.0"), actor
                )
            )
        stream = service.upgrade(identifier, command, actor)
        async for event in stream:
            if "已提交 r2" in event.message:
                settings.agent_cli.releases[CliId.CODEX].pop()
        assert event.receipt.state == CliState.ERROR
        assert "复检失败" in event.receipt.guidance
        assert event.receipt.connection.revision == 2
        assert (await service.connections(actor, 0, 10)).items[0].revision == 2
        assert len([call for call in process.calls if call.prompt]) == 2


ROOT = "/admin/platform/agent-cli"
CONNECTIONS = ROOT + "/connections"
MODELS = "/admin/platform/model-connections"
UPGRADE = {"expected_revision": 1, "target_version": "1.10.0"}
CONNECT = dict(
    cli="codex", name="隔离连接", model_id="demo", api_key="temporary-key", version="1.10.0"
)


def cli_client(environment, settings, token):
    """使用生产路由、中间件和异常处理器，复用隔离测试数据库与运行时。"""
    database, _, runtime, _, _ = environment
    app = create_app(settings)
    app.state.database = database
    app.state.runtime = runtime
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": f"Bearer {token}"},
    )


@pytest.fixture
async def browser(environment, credentials):
    async with cli_client(environment, environment[1], credentials[0]) as client:
        yield client


async def rejections(database, actor):
    async with database.sessions() as session:
        return (
            await session.scalars(
                select(AuditRecord)
                .where(
                    AuditRecord.tenant_id == actor.tenant_id,
                    AuditRecord.action == "http.request.rejected",
                )
                .order_by(AuditRecord.id)
            )
        ).all()


def progress(response):
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-ndjson")
    assert "temporary-key" not in response.text
    return [json.loads(line) for line in response.text.splitlines()]


async def test_cli_http_preflight_stream_and_audit(environment, connected, browser):
    receipt, process, actor = connected
    base = f"{CONNECTIONS}/{receipt.connection.id}"
    path = base + "/upgrade"
    assert (await browser.get(ROOT + "/presets", headers={"Authorization": ""})).status_code == 401
    before = len(process.calls)
    for payload, status in [
        ({**UPGRADE, "expected_revision": 2}, 409),
        ({**UPGRADE, "target_version": "2.0.0"}, 409),
        ({**UPGRADE, "expected_revision": 0}, 422),
    ]:
        response = await browser.post(path, json=payload)
        assert response.status_code == status, response.text
        assert response.headers["content-type"].startswith("application/json")
    assert len(process.calls) == before
    process.fail = True
    error = progress(await browser.post(path, json=UPGRADE))[-1]
    assert error["error_code"] == "CLI_UPDATE_FAILED" and error["status"] == 422
    assert [row.payload["status"] for row in await rejections(environment[0], actor)] == [
        401,
        409,
        409,
        422,
        422,
    ]
    assert (await rejections(environment[0], actor))[-1].resource_id.endswith("/{asset_id}/upgrade")
    process.fail = False
    events = progress(await browser.post(path, json=UPGRADE))
    assert len(events) == 4 and events[-1]["receipt"]["connection"]["revision"] == 2
    disabled = await browser.post(
        base + "/enabled", json={"expected_revision": 2, "enabled": False}
    )
    assert disabled.status_code == 200 and not disabled.json()["enabled"]
    assert (await browser.post(path, json={**UPGRADE, "expected_revision": 3})).status_code == 409


async def test_cli_http_metadata_and_tenant_boundaries(environment, connected, browser):
    from uuid import uuid4

    from identity_fixtures import ActorFixtureOptions, persisted_actor

    database, settings, _, _, _ = environment
    receipt, process, actor = connected
    base = f"{CONNECTIONS}/{receipt.connection.id}"
    model = f"{MODELS}/{receipt.connection.id}"
    assert (await browser.get(MODELS)).json()["total"] == 0
    assert (await browser.get(model)).status_code == 404
    for path in [
        MODELS + "?include_cli=true",
        model + "?metadata_only=true",
        model + "/catalog",
        CONNECTIONS,
    ]:
        response = await browser.get(path)
        assert response.status_code == 200
        assert not any(item in response.text for item in ("image_id", "temporary-key", "binding"))
    other_settings = settings.model_copy(update={"bootstrap_tenant_id": f"cli-{uuid4()}"})
    other = await persisted_actor(
        database,
        ActorFixtureOptions(tenant_id=other_settings.bootstrap_tenant_id, username="cli-other"),
    )
    token = await human_access_token(database, other_settings, other)
    async with cli_client(environment, other_settings, token) as outsider:
        directory = await outsider.get(ROOT + "/presets")
        assert directory.status_code == 200
        assert all(item["connectable"] == bool(item["credential"]) for item in directory.json())
        assert (await outsider.get(CONNECTIONS)).json()["total"] == 0
        before = len(process.calls)
        for suffix, payload in [
            ("/verify", {"expected_revision": 1}),
            ("/check", {"expected_revision": 1}),
            ("/upgrade", UPGRADE),
            ("/enabled", {"expected_revision": 1, "enabled": False}),
        ]:
            denied = await outsider.post(base + suffix, json=payload)
            assert denied.status_code == 404 and receipt.connection.name not in denied.text
        assert len(process.calls) == before
        assert [row.payload["status"] for row in await rejections(database, other)] == [404] * 4
        for path in [model + "?metadata_only=true", model + "/catalog"]:
            assert (await outsider.get(path)).status_code == 404
        created = await outsider.post(CONNECTIONS, json=CONNECT)
        assert created.status_code == 201 and "temporary-key" not in created.text
        assert (
            await browser.get(f"{MODELS}/{created.json()['connection']['id']}?metadata_only=true")
        ).status_code == 404
        assert (await browser.get(CONNECTIONS)).json()["total"] == 1


async def test_cli_http_forbidden(environment, connected):
    from agent_platform.api.dependencies import get_actor

    receipt, process, actor = connected
    database, settings, runtime, _, _ = environment
    app = create_app(settings)
    app.state.database = database
    app.state.runtime = runtime
    # 人工账号默认具有连接权限，仅此用例注入缺失能力的主体，仍走真实授权与拒绝审计。
    app.dependency_overrides[get_actor] = lambda: actor.model_copy(
        update={"permissions": frozenset()}
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        before = len(process.calls)
        assert (await client.get(ROOT + "/presets")).status_code == 403
        assert (await client.post(CONNECTIONS, json=CONNECT)).status_code == 403
        assert (
            await client.post(f"{CONNECTIONS}/{receipt.connection.id}/upgrade", json=UPGRADE)
        ).status_code == 403
        assert len(process.calls) == before
        assert [row.payload["status"] for row in await rejections(database, actor)] == [403] * 3


@pytest.mark.parametrize("operation", ["connect", "upgrade"])
@pytest.mark.parametrize("revoke", ["session", "identity", "permission"])
async def test_cli_http_revoke_during_verification(
    environment, connected, browser, monkeypatch, operation, revoke
):
    database, _, _, _, _ = environment
    receipt, process, actor = connected
    run = process.run
    denied = 403 if revoke == "permission" else 401

    async def revoke_before_return(call):
        reply = await run(call)
        if call.prompt and revoke == "permission":
            # 人工能力以账号类型固定映射。仅在此测试进程收窄普通账号能力，复查走真实读取链。
            permission = Permission.EDIT if operation == "connect" else Permission.CONNECTION_MANAGE
            monkeypatch.setattr(
                HumanPermissions, "STANDARD", HumanPermissions.STANDARD - {permission}
            )
        elif call.prompt:
            async with database.sessions.begin() as session:
                if revoke == "identity":
                    identity = await session.get(Identity, actor.internal_id)
                    identity.enabled = False
                else:
                    row = await session.scalar(
                        select(AuthSession).where(
                            AuthSession.identity_id == actor.internal_id,
                            AuthSession.revoked_at.is_(None),
                        )
                    )
                    row.revoked_at = utcnow()
        return reply

    monkeypatch.setattr(process, "run", revoke_before_return)
    if operation == "connect":
        response = await browser.post(CONNECTIONS, json=CONNECT)
        assert response.status_code == denied, response.text
    else:
        response = await browser.post(
            f"{CONNECTIONS}/{receipt.connection.id}/upgrade", json=UPGRADE
        )
        assert progress(response)[-1]["status"] == denied
    assert (await rejections(database, actor))[-1].payload["status"] == denied
    async with database.sessions() as session:
        revisions = (
            await session.scalars(
                select(AgentAsset.revision).where(AgentAsset.tenant_id == actor.tenant_id)
            )
        ).all()
        assert revisions == [1]


@pytest.mark.parametrize("unexpected", [True, False])
async def test_cli_http_releases_lock_before_error_event(
    environment, connected, browser, monkeypatch, unexpected
):
    from agent_platform.api.agents import cli as routes

    receipt, _, actor = connected
    original = routes.record_http_rejection
    observed = []

    async def fail_locked(self, asset_id, command, current):
        await self.get(asset_id, AssetKinds.CLI, current, lock=True)
        if unexpected:
            raise RuntimeError("temporary-key")
        raise DomainError("REVISION_CONFLICT", "其他请求已更改修订", 409)

    async def audit(request, status, code):
        observed.append(request.state.business_session.in_transaction())
        await original(request, status, code)

    monkeypatch.setattr(AgentAssetService, "revise_cli", fail_locked)
    monkeypatch.setattr(routes, "record_http_rejection", audit)
    error = progress(
        await browser.post(f"{CONNECTIONS}/{receipt.connection.id}/upgrade", json=UPGRADE)
    )[-1]
    assert observed == [False]
    assert error["status"] == (500 if unexpected else 409)
    assert error["error_code"] == (
        "CLI_UPGRADE_RESULT_UNKNOWN" if unexpected else "REVISION_CONFLICT"
    )
    assert (await rejections(environment[0], actor))[-1].payload["error_code"] == error[
        "error_code"
    ]
    assert (await browser.get(CONNECTIONS)).json()["items"][0]["revision"] == 1


@pytest.mark.parametrize("length", [400, 513])
async def test_cli_summary_and_followup_model_attempt(environment, connected, monkeypatch, length):
    """真实压缩、模型账本、凭据和续答，超额回退索引且不重发。"""
    from dataclasses import replace

    from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
    from langgraph.store.memory import InMemoryStore

    from agent_platform.adapters.agent_runtime.access import RuntimeAssetAccess
    from agent_platform.adapters.agent_runtime.budget import AgentBudget
    from agent_platform.adapters.agent_runtime.context_compaction import ContextCompactor
    from agent_platform.adapters.agent_runtime.factory import ModelGateway
    from agent_platform.adapters.agent_runtime.memory import ScopedAgentMemory
    from agent_platform.modules.agents.schemas import AgentConfig
    from agent_platform.modules.runs.service import RunService

    database, settings, runtime, _, _ = environment
    receipt, process, actor = connected
    async with database.sessions() as session:
        profiles = AgentProfileService(session, settings)
        detail = await profiles.describe(await profiles.get(receipt.profile_id, actor))
        config = AgentConfig.model_validate(detail["config"])
    conversations = ConversationService(database, settings)
    thread = await conversations.create(CreateThreadCommand(profile_id=receipt.profile_id), actor)
    accepted = await conversations.send(
        thread["id"], SendMessageCommand(content="继续", idempotency_key="compact"), actor
    )
    claim = await RunService(database, settings).claim(accepted["id"], kind="AGENT")
    budget = AgentBudget(database, claim, config)
    await budget.start()
    run = process.run
    requests = []

    async def respond(call):
        reply = await run(call)
        if not call.prompt:
            return reply
        requests.append(call)
        return "摘" * length if "压缩为简短事实摘要".encode() in call.prompt else "答" * 5000

    monkeypatch.setattr(process, "run", respond)

    async def emit(kind, payload):
        assert "temporary-key" not in str(payload)

    async with httpx.AsyncClient(trust_env=False) as client:
        gateway = ModelGateway(
            RuntimeAssetAccess(database, settings, claim), claim, config, client, cli=runtime.cli
        )
        compactor = ContextCompactor(
            window=gateway.window(),
            summarize=lambda messages: gateway.summarize(messages, budget),
            emit=emit,
        )
        history = await compactor.compact(
            [
                HumanMessage(content="原始目标 a@b.com"),
                AIMessage(content="@scope/pkg " + "历史" * 4000),
                HumanMessage(content="继续"),
            ],
            input_target=2000,
        )
        assert history[0].text == "原始目标 a@b.com" and history[-1].text == "继续"
        assert ("摘" * length if length <= 512 else "仅索引") in history[1].text
        # 独立的内存 Store 只验证跨会话投影，平台账本与凭据仍使用集成数据库。
        store = InMemoryStore()
        memory_config = config.model_copy(deep=True)
        memory_config.memory.enabled = memory_config.memory.cross_thread = True
        previous = replace(claim, run_id="earlier", inputs={"thread_id": "other", "input": "@doc"})
        await ScopedAgentMemory(store, previous, memory_config).remember("memory@example.org")
        memory = await ScopedAgentMemory(store, claim, memory_config).read()
        assert "memory@example.org" in memory
        answer = await (await gateway.model(budget)).ainvoke(
            [SystemMessage(content=memory), *history]
        )
        assert answer.text == "答" * 5000
        assert len(requests) == 2
        for request in requests:
            assert b"@" not in request.prompt and len(request.prompt.splitlines()) == 1
        # 用户原文受保护，摘要请求只投影历史，续答才能重新看到原始目标。
        assert "a@b.com" not in str(json.loads(requests[0].prompt)["messages"])
        decoded = json.loads(requests[1].prompt)["messages"]
        assert "a@b.com" in str(decoded) and "memory@example.org" in str(decoded)


async def test_cli_gemini_http_with_isolated_process(
    environment, credentials, browser, tmp_path, monkeypatch
):
    """走真实进程和管道，用临时可执行文件验证隔离参数、拒绝工具、回收超时与预设合并。"""
    import sys

    from agent_platform.adapters.agent_cli.process import PodmanProcess

    _, settings, runtime, _, _ = environment
    settings.agent_cli = CliDeployment(
        releases={CliId.GEMINI: [CliRelease(version="1.10.0", image_id="b" * 64)]},
        request_seconds=1,
        concurrency=1,
    )
    runtime.cli = CliRuntime(settings.agent_cli)
    binary = tmp_path / "podman"
    log = tmp_path / "calls"
    binary.write_text(f"""#!{sys.executable}
import sys,os,json,time
with open({str(log)!r}, "a") as record:
    print(json.dumps(sys.argv[1:]),file=record)
if sys.argv[1]=='rm':
    sys.exit(0)
if '--version' in sys.argv:
    print('1.10.0')
    sys.exit(0)
model=sys.argv[sys.argv.index('--model')+1]
if model=='timeout':
    time.sleep(10)
print(json.dumps(dict(response="OK",stats=dict(tools=dict(totalCalls=int(model=='tool'),byName={{}})))))
""")
    binary.chmod(0o700)
    monkeypatch.setattr(PodmanProcess, "BINARY", str(binary))
    monkeypatch.setattr("os.geteuid", lambda: 1000)
    results = await asyncio.gather(*(browser.get(ROOT + "/presets") for _ in range(4)))
    assert all(result.status_code == 200 for result in results)
    assert len(log.read_text().splitlines()) == 1
    for model, expected in [("tool", 422), ("timeout", 422), ("safe", 201)]:
        response = await browser.post(
            CONNECTIONS, json={**CONNECT, "cli": "gemini", "model_id": model}
        )
        assert response.status_code == expected
        assert "temporary-key" not in response.text
    assert (await browser.get(CONNECTIONS)).json()["total"] == 1
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert "temporary-key" not in str(calls)
    (cleanup,) = [args for args in calls if args[0] == "rm"]
    assert cleanup[:3] == ["rm", "--force", "--time=0"]
    for args in calls:
        if args[0] == "run":
            assert {
                "--stop-timeout=0",
                "--init",
                "--read-only-tmpfs=false",
                "--memory-swap=1g",
                "--tmpfs=/tmp:rw,nosuid,nodev,noexec,size=128m,mode=1777",
                f"--mount=type=bind,src={PodmanProcess.GEMINI_POLICY},dst=/etc/gemini-cli,ro=true",
            } <= set(args)


class OfficialFixture:
    """模拟受控容器进程，只生成合成凭据。其余权限、事务、HTTP 和 Worker 使用生产路径。"""

    def __init__(self, cli: CliId = CliId.CODEX):
        self.cli = cli
        self.granted = asyncio.Event()
        self.reaped = asyncio.Event()
        self.invocations = 0
        self.leak = False

    async def run(self, call):
        if call.challenge:
            try:
                assert call.device and not call.key
                call.challenge("DEMO-ONLY")
                await self.granted.wait()
                if self.cli == CliId.KIMI:
                    return json.dumps(
                        {
                            "access_token": "fixture.access.token",
                            "refresh_token": "synthetic-refresh",
                            "expires_at": 2100000000,
                            "expires_in": 3600,
                            "scope": "",
                            "token_type": "Bearer",
                        }
                    )
                return json.dumps(
                    {
                        "auth_mode": "chatgpt",
                        "last_refresh": "2026-12-01T00:00:00Z",
                        "tokens": {
                            "id_token": "fixture.id.token",
                            "access_token": "fixture.access.token",
                            "refresh_token": "synthetic-refresh",
                        },
                    }
                )
            finally:
                self.reaped.set()
        if self.cli == CliId.KIMI:
            if not call.prompt:
                return call.release.version
            self.invocations += 1
            if call.device:
                assert "fixture.access.token" in call.key
            session = "session_00000000-0000-0000-0000-000000000000"
            command = f"kimi -r {session}"
            return "\n".join(
                json.dumps(event)
                for event in (
                    {"role": "meta", "type": "system.version", "version": call.release.version},
                    {"role": "assistant", "content": "fixture.access.token" if self.leak else "OK"},
                    {
                        "role": "meta",
                        "type": "session.resume_hint",
                        "session_id": session,
                        "command": command,
                        "content": f"To resume this session: {command}",
                    },
                )
            )
        if not call.prompt:
            return f"codex-cli {call.release.version}"
        self.invocations += 1
        if call.device:
            assert "fixture.access.token" in call.key
        assert "synthetic-refresh" not in repr(call)
        return "fixture.access.token" if self.leak else "OK"


@pytest.fixture
async def official(environment, request):
    cli = getattr(request, "param", CliId.CODEX)
    version = "2.11.0" if cli == CliId.KIMI else "1.10.0"
    _, settings, runtime, _, _ = environment
    image = "b" * 64
    settings.agent_cli = CliDeployment(
        releases={cli: [CliRelease(image_id=image, version=version)]},
        device_images={cli: [image]},
    )
    process = OfficialFixture(cli)
    runtime.cli = CliRuntime(settings.agent_cli, process=process)
    return process


LOGINS = ROOT + "/logins"
CREATE_DEVICE = {"create": {key: value for key, value in CONNECT.items() if key != "api_key"}}


def device_payload(cli: CliId):
    """两种登录共用同一组归属、授权和重复提交场景。"""
    if cli == CliId.KIMI:
        return {
            "create": {
                **CREATE_DEVICE["create"],
                "cli": "kimi",
                "version": "2.11.0",
                "model_id": "kimi-k3",
            }
        }
    return CREATE_DEVICE


async def start_device(browser, process, payload=None):
    result = await browser.post(LOGINS, json=payload or device_payload(process.cli))
    assert result.status_code == 201 and result.headers["cache-control"] == "no-store"
    path = LOGINS + "/" + result.json()["login_id"]
    async with asyncio.timeout(3):
        while True:
            state = await browser.get(path)
            assert state.status_code == 200 and state.headers["cache-control"] == "no-store"
            if state.json()["phase"] == "waiting":
                assert state.json()["user_code"] == "DEMO-ONLY"
                if process.cli == CliId.KIMI:
                    assert (
                        state.json()["verification_url"]
                        == "https://www.kimi.com/code/authorize_device"
                    )
                return path
            await asyncio.sleep(0.01)


async def approve_device(browser, process, path, expected="ready"):
    process.granted.set()
    async with asyncio.timeout(3):
        while True:
            state = await browser.get(path)
            assert state.status_code == 200
            assert "synthetic-refresh" not in state.text and "fixture.access" not in state.text
            if state.json()["phase"] == expected:
                assert state.json()["user_code"] is None
                break
            await asyncio.sleep(0.01)
    process.granted.clear()


@pytest.mark.parametrize("official", [CliId.CODEX, CliId.KIMI], indirect=True)
async def test_official_create_renew_rotate_replay_and_disable(
    environment, credentials, official, browser, caplog
):
    database, settings, runtime, persistence, _ = environment
    _, actor = credentials
    path = await start_device(browser, official)
    assert (await browser.post(path + "/finish")).status_code == 409
    await approve_device(browser, official, path)
    results = await asyncio.gather(*(browser.post(path + "/finish") for _ in range(2)))
    assert sorted(response.status_code for response in results) == [200, 404]
    saved = next(response.json() for response in results if response.status_code == 200)
    assert saved["profile_id"] and saved["connection"]["auth_mode"] == "device_code"
    uid = saved["connection"]["id"]
    base = f"{CONNECTIONS}/{uid}"
    async with database.sessions() as session:
        row = await session.scalar(select(AgentAsset).where(AgentAsset.uid == uid))
        assert row.encrypted_credential and "fixture.access" not in row.encrypted_credential
        first = row.encrypted_credential
        other = actor.model_copy(update={"internal_id": actor.internal_id + 1})
        with pytest.raises(DomainError, match="本人"):
            await AgentAssetService(session, settings).credential(uid, AssetKinds.CLI, other)
        await AgentProfileService(session, settings).publish(saved["profile_id"], 1, actor)
    conversations = ConversationService(database, settings)
    thread = await conversations.create(CreateThreadCommand(profile_id=saved["profile_id"]), actor)

    async def ask(key):
        accepted = await conversations.send(
            thread["id"], SendMessageCommand(content="验证", idempotency_key=key), actor
        )
        await AgentWorker(database, settings, runtime, persistence).execute(accepted["id"])
        return await conversations.get_run(accepted["id"], actor)

    run = await ask("before")
    assert run["status"] == "SUCCEEDED"
    path = await start_device(browser, official, {"connection_id": uid, "expected_revision": 1})
    await approve_device(browser, official, path)
    renewed = await browser.post(path + "/finish")
    assert renewed.json()["connection"]["revision"] == 2 and renewed.json()["profile_id"] is None
    assert (await browser.post(base + "/verify", json={"expected_revision": 2})).json()[
        "state"
    ] == "available"
    key = await browser.post(
        base + "/api-key", json={"expected_revision": 2, "api_key": "sample-replacement"}
    )
    assert key.json()["connection"]["auth_mode"] == "api_key"
    calls = official.invocations
    previous = await ask("after")
    assert previous["status"] == "FAILED" and official.invocations == calls
    async with database.sessions() as session:
        row = await session.scalar(select(AgentAsset).where(AgentAsset.uid == uid))
        revisions = (
            await session.scalars(
                select(AgentAssetRevision).where(AgentAssetRevision.asset_id == row.id)
            )
        ).all()
        assert row.encrypted_credential != first and len(revisions) == 3
        audit = (
            await session.scalars(
                select(AuditRecord).where(AuditRecord.tenant_id == actor.tenant_id)
            )
        ).all()
        evidence = (
            str([entry.payload for entry in audit])
            + str([r.config for r in revisions])
            + str(saved)
            + str(run)
            + key.text
            + renewed.text
            + caplog.text
        )
        assert all(
            value not in evidence
            for value in (
                "fixture.access",
                "synthetic-refresh",
                "sample-replacement",
                "DEMO-ONLY",
                first,
            )
        )
    assert (
        await browser.post(base + "/enabled", json={"expected_revision": 3, "enabled": False})
    ).status_code == 200
    async with database.sessions() as session:
        assert (
            await session.scalar(select(AgentAsset).where(AgentAsset.uid == uid))
        ).encrypted_credential is None
    assert (
        await browser.post(base + "/enabled", json={"expected_revision": 4, "enabled": True})
    ).status_code == 409


@pytest.mark.parametrize("official", [CliId.CODEX, CliId.KIMI], indirect=True)
async def test_device_cancel_binding_and_modes(environment, credentials, official, browser):
    database, settings, runtime, _, _ = environment
    _, actor = credentials
    presets = (await browser.get(ROOT + "/presets")).json()
    assert [p["cli"] for p in presets if p["device_available"]] == [official.cli]
    assert {p["cli"] for p in presets if "device_code" in p["auth_modes"]} == {"codex", "kimi"}
    assert (
        await browser.post(LOGINS, json={**CREATE_DEVICE, "callback": "https://invalid.example"})
    ).status_code == 422
    path = await start_device(browser, official)
    assert (await browser.post(LOGINS, json=device_payload(official.cli))).status_code == 409
    async with database.sessions() as session:
        service = CliService(session, settings, runtime.cli)
        for update in [
            {"internal_id": actor.internal_id + 1},
            {"session_id": "other"},
            {"tenant_id": "other"},
        ]:
            outsider = actor.model_copy(update=update)
            for method in (service.poll, service.cancel, service.finish):
                with pytest.raises(DomainError, match="不可用"):
                    await method(path.split("/")[-1], outsider)
    assert (await browser.delete(path)).status_code == 204
    assert official.reaped.is_set()
    assert (await browser.get(path)).status_code == 404
    assert (await browser.get(CONNECTIONS)).json()["total"] == 0


@pytest.mark.parametrize("official", [CliId.CODEX, CliId.KIMI], indirect=True)
async def test_device_echo_rejected_and_write_permission_rechecked(
    environment, credentials, official, browser, monkeypatch
):
    database, settings, runtime, _, _ = environment
    actor = credentials[1]
    official.leak = True
    path = await start_device(browser, official)
    await approve_device(browser, official, path, "failed")
    assert (await browser.post(path + "/finish")).status_code == 409
    await browser.delete(path)
    official.leak = False
    path = await start_device(browser, official)
    await approve_device(browser, official, path)
    monkeypatch.setattr(HumanPermissions, "STANDARD", HumanPermissions.STANDARD - {Permission.EDIT})
    async with database.sessions() as session:
        # 模拟请求已通过入口鉴权，但落库前业务权限被撤销。
        with pytest.raises(DomainError) as exc:
            await CliService(session, settings, runtime.cli).finish(path.split("/")[-1], actor)
        assert exc.value.status_code == 403
    assert (await browser.get(CONNECTIONS)).json()["total"] == 0
    assert (await browser.post(path + "/finish")).status_code == 404


async def test_stale_login_cannot_restore_disabled_secret(browser, official, environment):
    saved = (await browser.post(CONNECTIONS, json=CONNECT)).json()
    uid = saved["connection"]["id"]
    path = await start_device(browser, official, {"connection_id": uid, "expected_revision": 1})
    await approve_device(browser, official, path)
    assert (
        await browser.post(
            f"{CONNECTIONS}/{uid}/enabled", json={"expected_revision": 1, "enabled": False}
        )
    ).status_code == 200
    assert (await browser.post(path + "/finish")).status_code == 409
    async with environment[0].sessions() as session:
        row = await session.scalar(select(AgentAsset).where(AgentAsset.uid == uid))
        assert not row.enabled and row.encrypted_credential is None and row.revision == 2


async def test_disable_during_version_probe_blocks_credential_injection(
    environment, connected, monkeypatch
):
    """并发停用发生在离线验版时，付费请求和旧凭据均不能离开平台。"""
    database, settings, runtime, _, _ = environment
    receipt, process, actor = connected
    identifier = receipt.connection.id
    run = process.run
    process.calls.clear()

    async def revoke(call: Invocation) -> str:
        result = await run(call)
        async with database.sessions() as session:
            await CliService(session, settings, runtime.cli).toggle(
                identifier, CliToggle(expected_revision=1, enabled=False), actor
            )
        return result

    monkeypatch.setattr(process, "run", revoke)
    async with database.sessions() as session:
        health = await CliService(session, settings, runtime.cli).verify(
            identifier, CliRevision(expected_revision=1), actor
        )
    assert health.state == CliState.ERROR
    assert len(process.calls) == 1
    assert not process.calls[0].key and not process.calls[0].prompt


@pytest.mark.parametrize("official", [CliId.CODEX, CliId.KIMI], indirect=True)
async def test_switch_key_to_device_and_upgrade_only_approved_image(
    environment, official, browser, monkeypatch
):
    """换证后只在单独批准的镜像预检。更新流不携带账号材料，原密文保持不变。"""
    database, settings, _, _, _ = environment
    command = CONNECT
    if official.cli == CliId.KIMI:
        command = {**CONNECT, "cli": "kimi", "version": "2.11.0", "model_id": "kimi-k3"}
    uid = (await browser.post(CONNECTIONS, json=command)).json()["connection"]["id"]
    path = await start_device(browser, official, {"connection_id": uid, "expected_revision": 1})
    await approve_device(browser, official, path)
    switched = (await browser.post(path + "/finish")).json()["connection"]
    assert switched["auth_mode"] == "device_code" and switched["revision"] == 2
    base = f"{CONNECTIONS}/{uid}"
    async with database.sessions() as session:
        asset = await session.scalar(select(AgentAsset).where(AgentAsset.uid == uid))
        encrypted = asset.encrypted_credential
    next_image = CliRelease(
        version="2.11.1" if official.cli == CliId.KIMI else "1.11.0", image_id="c" * 64
    )
    settings.agent_cli.releases[official.cli].append(next_image)
    upgrade = {"expected_revision": 2, "target_version": next_image.version}
    before = official.invocations
    denied = progress(await browser.post(base + "/upgrade", json=upgrade))
    assert denied[-1]["error_code"] == "CLI_UPDATE_FAILED" and official.invocations == before
    settings.agent_cli.device_images[official.cli].append(next_image.image_id)
    if official.cli == CliId.KIMI:
        # 2.11.1 仅为未来协议替身。审批不能绕过生产注册表的固定版本限制。
        from dataclasses import replace

        from agent_platform.adapters.agent_cli import china_protocols
        from agent_platform.adapters.agent_cli.registry import CliRegistry

        denied = progress(await browser.post(base + "/upgrade", json=upgrade))
        assert denied[-1]["error_code"] == "CLI_UPDATE_FAILED" and official.invocations == before
        versions = (*china_protocols.KIMI_VERSIONS, next_image.version)
        monkeypatch.setattr(china_protocols, "KIMI_VERSIONS", versions)
        runtime = environment[2].cli
        adapter = runtime.registry.require(official.cli)
        runtime.registry = CliRegistry([replace(adapter, supported_versions=versions)])
    result = await browser.post(base + "/upgrade", json=upgrade)
    assert "synthetic-refresh" not in result.text and "fixture.access" not in result.text
    updated = progress(result)[-1]["receipt"]["connection"]
    assert updated["revision"] == 3 and updated["version"] == next_image.version
    assert updated["auth_mode"] == "device_code" and official.invocations == before + 1
    async with database.sessions() as session:
        asset = await session.scalar(select(AgentAsset).where(AgentAsset.uid == uid))
        assert asset.encrypted_credential == encrypted


async def same_tenant_client(environment, *, admin=False):
    """使用真实同租户人工会话验证所有者与安全管理员之间的边界。"""
    from identity_fixtures import ActorFixtureOptions, persisted_actor

    database, settings, _, _, actor = environment
    other = await persisted_actor(
        database,
        ActorFixtureOptions(
            tenant_id=actor.tenant_id,
            username="cli-security" if admin else "cli-peer",
            is_admin=admin,
            password_hash=await PasswordAuthenticator(settings).hash("synthetic-admin")
            if admin
            else None,
        ),
    )
    token = await human_access_token(database, settings, other)
    async with database.sessions() as session:
        current = await IdentityService(session, settings).authenticate(token)
    return cli_client(environment, settings, token), current


async def saved_device(browser, official):
    login = await start_device(browser, official)
    await approve_device(browser, official, login)
    receipt = await browser.post(login + "/finish")
    assert receipt.status_code == 200
    return receipt.json()["connection"]["id"]


@pytest.mark.parametrize("emergency", [False, True])
@pytest.mark.parametrize("official", [CliId.CODEX, CliId.KIMI], indirect=True)
async def test_device_revoke_preserves_ownership(environment, official, browser, emergency):
    database = environment[0]
    uid = await saved_device(browser, official)
    path = f"{CONNECTIONS}/{uid}"
    off = {"expected_revision": 1, "enabled": False}
    revoke = {**off, "emergency_revoke": True}
    peer, _ = await same_tenant_client(environment)
    admin, security_actor = await same_tenant_client(environment, admin=True)
    async with database.sessions() as session:
        first = await session.scalar(select(AgentAsset).where(AgentAsset.uid == uid))
        encrypted = first.encrypted_credential
    async with peer, admin:
        for client, body in [(peer, off), (peer, revoke), (admin, off)]:
            assert (await client.post(path + "/enabled", json=body)).status_code == 403
        assert (
            await browser.post(path + "/enabled", json={**off, "enabled": True})
        ).status_code == 409
        async with database.sessions() as session:
            asset = await session.scalar(select(AgentAsset).where(AgentAsset.uid == uid))
            assert asset.revision == 1 and asset.enabled and asset.encrypted_credential == encrypted
        if emergency:
            response = await admin.post(path + "/enabled", json=revoke)
        else:
            response = await browser.post(path + "/enabled", json=off)
        assert response.status_code == 200 and response.json()["revision"] == 2
        async with database.sessions() as session:
            asset = await session.scalar(select(AgentAsset).where(AgentAsset.uid == uid))
            assert not asset.enabled and asset.encrypted_credential is None
            event = await session.scalar(
                select(AuditRecord).where(
                    AuditRecord.resource_id == uid,
                    AuditRecord.action == "agent_asset.cli.emergency_revoke",
                )
            )
            if emergency:
                assert event is not None and event.actor_id == security_actor.internal_id
                assert event.payload["enabled"] is False and event.payload["revision"] == 2
            else:
                assert event is None
        for client in (peer, admin):
            assert (
                await client.post(
                    path + "/api-key",
                    json={"api_key": "sample-replacement", "expected_revision": 2},
                )
            ).status_code == 403
            assert (
                await client.post(LOGINS, json={"connection_id": uid, "expected_revision": 2})
            ).status_code == 403
        login = await start_device(
            browser, official, {"connection_id": uid, "expected_revision": 2}
        )
        await approve_device(browser, official, login)
        assert (await browser.post(login + "/finish")).json()["connection"]["revision"] == 3


@pytest.mark.parametrize("official", [CliId.CODEX, CliId.KIMI], indirect=True)
async def test_device_upgrade_rechecks_owner_and_image_in_lock(
    environment, official, browser, credentials
):
    database, settings, _, _, _ = environment
    uid = await saved_device(browser, official)
    candidate = CliRelease(
        version="2.11.1" if official.cli == CliId.KIMI else "1.11.0", image_id="c" * 64
    )
    settings.agent_cli.releases[official.cli].append(candidate)
    settings.agent_cli.device_images[official.cli].append(candidate.image_id)
    upgrade = CliUpgrade(expected_revision=1, target_version=candidate.version)
    peer, other = await same_tenant_client(environment, admin=True)
    async with peer, database.sessions() as session:
        assets = AgentAssetService(session, settings)
        with pytest.raises(DomainError) as denied:
            await assets.revise_cli(uid, upgrade, other)
        assert denied.value.status_code == 403
        await session.rollback()
        from dataclasses import replace

        from agent_platform.adapters.agent_cli.registry import CliRegistry

        adapter = CliRegistry().require(official.cli)
        for withdrawn in (
            replace(adapter, supported_versions=("9.9.9",)),
            replace(adapter, device_login=(), supported_versions=(candidate.version,)),
            replace(adapter, device_model="other-model", supported_versions=(candidate.version,)),
        ):
            registry = CliRegistry([withdrawn])
            locked = AgentAssetService(session, settings, cli_registry=registry)
            with pytest.raises(DomainError) as unavailable:
                await locked.revise_cli(uid, upgrade, credentials[1])
            assert unavailable.value.code == "CLI_LOGIN_UNAVAILABLE"
            await session.rollback()
        settings.agent_cli.device_images[official.cli].remove(candidate.image_id)
        with pytest.raises(DomainError) as revoked:
            await assets.revise_cli(uid, upgrade, credentials[1])
        assert revoked.value.code == "CLI_LOGIN_UNAVAILABLE"
        await session.rollback()
        asset = await session.scalar(select(AgentAsset).where(AgentAsset.uid == uid))
        assert asset.revision == 1 and asset.encrypted_credential


@pytest.mark.parametrize(
    "action", ["logout", "logout-all", "sessions", "disable", "reset-password"]
)
@pytest.mark.parametrize("official", [CliId.CODEX, CliId.KIMI], indirect=True)
async def test_revoking_console_session_reaps_login(
    environment, credentials, official, browser, action
):
    """登录任务在真实会话或账号撤销提交后释放，不必等待浏览器再次轮询。"""
    from uuid import uuid4

    actor = credentials[1]
    await start_device(browser, official)
    assert not official.reaped.is_set()
    if action in {"disable", "reset-password"}:
        admin, _ = await same_tenant_client(environment, admin=True)
        async with environment[0].sessions.begin() as session:
            session.add(TenantSecurityPolicy(tenant_id=actor.tenant_id))
            identity = await session.get(Identity, actor.internal_id)
            body = {"expected_revision": identity.revision, "reason": "测试主动回收"}
        if action == "reset-password":
            body["operation_id"] = str(uuid4())
        async with admin:
            result = await admin.post(f"/admin/platform/accounts/{actor.id}/{action}", json=body)
        assert result.status_code == 200
    else:
        if action == "sessions":
            result = await browser.request(
                "DELETE", f"/admin/platform/auth/sessions/{actor.session_id}", json={}
            )
        else:
            result = await browser.post(f"/admin/platform/auth/{action}", json={})
        assert result.status_code == 204
    assert official.reaped.is_set()
    assert not environment[2].cli.logins.items


@pytest.mark.parametrize("official", [CliId.CODEX, CliId.KIMI], indirect=True)
async def test_device_cipher_rejects_cross_cli_binding(environment, official, browser, credentials):
    """故意在未提交事务内互换厂商，当前凭据和延迟取密均须在运行前失败。"""
    from agent_platform.modules.agent_cli.contracts import CliBinding

    database, settings, runtime, _, _ = environment
    uid = await saved_device(browser, official)
    actor = credentials[1]
    opposite = CliId.KIMI if official.cli == CliId.CODEX else CliId.CODEX
    async with database.sessions() as session:
        assets = AgentAssetService(session, settings)
        asset = await assets.get(uid, AssetKinds.CLI, actor)
        revision = await assets.revision(asset)
        binding = CliBinding.model_validate(revision.config["binding"])
        assert (await assets.credential(uid, AssetKinds.CLI, actor))["cli"] == official.cli
        config = dict(revision.config)
        config["binding"] = binding.model_copy(update={"cli": opposite}).model_dump(mode="json")
        revision.config = config
        await session.flush()
        before = official.invocations

        async def resolve() -> str:
            secret = await assets.credential(uid, AssetKinds.CLI, actor)
            return str(secret["device_code"])

        with pytest.raises(DomainError) as invalid:
            await resolve()
        assert (invalid.value.code, invalid.value.status_code) == ("CLI_AUTH", 409)
        with pytest.raises(DomainError, match="凭据已失效") as refusal:
            await runtime.cli.complete(binding, resolve, "probe")
        assert refusal.value.code == "CLI_AUTH" and official.invocations == before
        revision.config = {**config, "binding": binding.model_dump(mode="json")}
        envelope = await assets.credential(uid, AssetKinds.CLI, actor)
        del envelope["cli"]
        asset.encrypted_credential = assets._encrypt_credential(AssetKinds.CLI, envelope)
        await session.flush()
        with pytest.raises(DomainError, match="凭据已失效") as legacy:
            await runtime.cli.complete(binding, resolve, "probe")
        assert legacy.value.code == "CLI_AUTH" and official.invocations == before
        await session.rollback()
