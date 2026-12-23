"""真实MySQL/ASGI验证新建token默认、历史缺省与模型发送前持久预留；模型传输为替身。"""

import asyncio
import os
import sys
from copy import deepcopy

import httpx
import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from langchain_core.messages import HumanMessage
from pydantic import JsonValue, TypeAdapter
from runtime_fixtures import human_access_token, usage_by_uid
from sqlalchemy.engine import make_url
from test_core import core as core

from agent_platform.adapters.agent_runtime.access import RuntimeAssetAccess
from agent_platform.adapters.agent_runtime.budget import AgentBudget
from agent_platform.adapters.agent_runtime.factory import ModelGateway
from agent_platform.api.app import create_app
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, aware, database_now, new_id, utcnow
from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.config_loader import AgentConfigLoader
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import AgentRun
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.recovery import AgentRecoveryService, RecoverAgentCommand
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    AgentCreationDefaults,
    CreateAgentCommand,
    CreateThreadCommand,
    ModelCapabilities,
    ModelConnectionCommand,
    ModelCredential,
    SendMessageCommand,
    UpdateAgentCommand,
)
from agent_platform.modules.agents.usage_models import ModelRequestOutcome
from agent_platform.modules.agents.writer import AgentWriterService
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.json import digest

pytestmark = pytest.mark.integration
type AgentEnvironment = tuple[Database, Settings, Actor]


@pytest.fixture(autouse=True, scope="module")
def explicit_qa_database() -> None:
    """本组历史夹具只写显式导出的隔离QA，禁止回退读取日常.env。"""
    port = os.environ.get("AGENT_PLATFORM_TEST_MYSQL_PORT")
    if port is None:
        pytest.skip("需要显式指定隔离QA端口")
    url = make_url(Settings(_env_file=None).database_url)
    assert url.drivername == "mysql+asyncmy" and url.host == "127.0.0.1" and url.port == int(port)


async def model_draft(environment: AgentEnvironment, config: AgentConfig) -> str:
    """只登记合成端点并创建草稿，固定模型引用时保留传入的全部预算。"""
    database, settings, actor = environment
    async with database.sessions() as session:
        model = await AgentAssetService(session, settings).create_model(
            ModelConnectionCommand(
                name="token预算合成模型",
                base_url="https://model.invalid/v1",
                model_ids=["fake"],
                credential=ModelCredential(api_key="synthetic-test-only"),
                capabilities=ModelCapabilities(
                    streaming=True, structured_output=False, temperature=False, top_p=False
                ),
            ),
            actor,
        )
        fixed = config.model_copy(deep=True)
        fixed.model.connection_id = str(model["id"])
        fixed.model.model_id = "fake"
        profile = await AgentProfileService(session, settings).create(
            CreateAgentCommand(name="token预算验证", config=fixed), actor
        )
        return str(profile["id"])


async def accept_draft(environment: AgentEnvironment, profile_id: str) -> Run:
    """经真实发布、会话和消息服务固定一次运行，不发送模型请求。"""
    database, settings, actor = environment
    async with database.sessions() as session:
        await AgentProfileService(session, settings).publish(profile_id, 1, actor)
    conversations = ConversationService(database, settings)
    thread = await conversations.create(CreateThreadCommand(profile_id=profile_id), actor)
    accepted = await conversations.send(
        str(thread["id"]), SendMessageCommand(content="合成验证", idempotency_key=new_id()), actor
    )
    return await RunService(database, settings).get(str(accepted["id"]), actor)


async def test_http_defaults_and_token_bounds_preserve_explicit_legacy_revisions(
    core: AgentEnvironment,
) -> None:
    database, settings, actor = core
    token = await human_access_token(database, settings, actor)
    app = create_app(settings)
    app.state.database = database
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://testserver",
        headers={"Authorization": f"Bearer {token}"},
    ) as client:
        created = await client.post("/admin/riskcenter/agents", json={"name": "默认预算"})
        assert created.status_code == 201
        defaults = AgentConfig.model_validate(created.json()["config"])
        assert defaults.model.max_tokens == AgentCreationDefaults.MODEL_OUTPUT_TOKENS
        assert defaults.memory.context_token_budget is None
        assert defaults.execution.timeout_seconds is None
        assert defaults.execution.max_model_calls == 10000
        assert defaults.execution.max_tool_calls == 100000
        assert defaults.execution.max_tokens == 1000000000
        assert defaults == AgentConfig.for_creation()

        legacy = AgentConfig().model_dump(mode="json")
        explicit = await client.post("/admin/riskcenter/agents", json={"name": "旧显式预算", "config": legacy})
        assert explicit.status_code == 201 and explicit.json()["config"] == legacy
        profile_id = explicit.json()["id"]
        changed = deepcopy(legacy)
        changed["model"]["max_tokens"] = AgentCreationDefaults.MAX_MODEL_OUTPUT_TOKENS
        changed["memory"]["context_token_budget"] = 128000
        saved = await client.patch(
            f"/admin/riskcenter/agents/{profile_id}", json={"expected_revision": 1, "config": changed}
        )
        assert saved.status_code == 200
        assert saved.json()["config"] == changed
        elevated = deepcopy(changed)
        elevated["execution"] = defaults.execution.model_dump(mode="json")
        high_saved = await client.patch(
            f"/admin/riskcenter/agents/{profile_id}", json={"expected_revision": 2, "config": elevated}
        )
        assert high_saved.status_code == 200 and high_saved.json()["config"] == elevated
        for section, field, maximum in (
            ("model", "max_tokens", AgentCreationDefaults.MAX_MODEL_OUTPUT_TOKENS),
            ("memory", "context_token_budget", 128000),
            ("execution", "timeout_seconds", 86400), ("execution", "max_model_calls", 10000),
            ("execution", "max_tool_calls", 100000), ("execution", "max_tokens", 1000000000),
        ):
            excessive = deepcopy(elevated)
            excessive[section][field] = maximum + 1
            rejected = await client.patch(
                f"/admin/riskcenter/agents/{profile_id}", json={"expected_revision": 3, "config": excessive}
            )
            assert rejected.status_code == 422
            assert rejected.json()["error"]["code"] == "VALIDATION_ERROR"
            assert f"body.config.{section}.{field}" in rejected.json()["error"]["fields"]
        latest = (await client.get(f"/admin/riskcenter/agents/{profile_id}")).json()
        original = (await client.get(f"/admin/riskcenter/agents/{profile_id}/versions/1")).json()
        assert latest["revision"] == 3 and latest["config"] == elevated
        assert original["config"] == legacy


async def test_omitted_historical_budgets_preserve_profile_and_fixed_run(
    core: AgentEnvironment,
) -> None:
    database, settings, actor = core
    profile_id = await model_draft(core, AgentConfig())
    async with database.sessions() as session:
        service = AgentProfileService(session, settings)
        profile = await service.get(profile_id, actor)
        revision = await service.revision(profile, 1)
        historical = deepcopy(revision.config)
        for section, field in (
            ("model", "max_tokens"), ("memory", "context_token_budget"), ("execution", "max_tokens"),
            ("execution", "timeout_seconds"), ("execution", "max_model_calls"),
            ("execution", "max_tool_calls"),
        ):
            options = historical[section]
            assert isinstance(options, dict)
            options.pop(field)
        # 仅在隔离夹具中构造历史未规范化草稿；生产保存始终写完整不可变配置。
        revision.config = historical
        revision.digest = digest(historical)
        await session.commit()
    run = await accept_draft(core, profile_id)
    fixed_before = deepcopy(run.bundle)
    assert run.bundle["config"] == historical
    loaded = AgentConfigLoader.load(run.bundle["config"]).config
    assert loaded.model.max_tokens == 4096
    assert loaded.memory.context_token_budget == 16000
    assert loaded.execution.max_tokens == 32000
    assert loaded.execution.timeout_seconds == 120
    assert loaded.execution.max_model_calls == 10
    assert loaded.execution.max_tool_calls == 20
    assert 119 <= (run.deadline - run.created_at).total_seconds() <= 121
    async with database.sessions() as session:
        service = AgentProfileService(session, settings)
        edited = AgentConfig.for_creation()
        edited.model.connection_id = loaded.model.connection_id
        edited.model.model_id = loaded.model.model_id
        await service.update(profile_id, UpdateAgentCommand(expected_revision=1, config=edited), actor)
        original = await service.version(profile_id, 1, actor)
        assert original["config"] == historical
    reread = await RunService(database, settings).get(run.uid, actor)
    assert reread.bundle == fixed_before and reread.bundle_digest == run.bundle_digest
    assert reread.deadline == run.deadline


async def test_new_default_payload_is_reserved_before_fake_model_transport(
    core: AgentEnvironment, offline_endpoint_ip: str
) -> None:
    database, settings, _ = core
    config = AgentConfig.for_creation()
    config.model.streaming = False
    profile_id = await model_draft(core, config)
    run = await accept_draft(core, profile_id)
    claim = await RunService(database, settings).claim(run.uid, kind="AGENT")
    assert claim is not None
    fixed = AgentConfigLoader.load(claim.bundle["config"]).config
    previous_model_calls, previous_tool_calls, previous_tokens = 100, 200, 1000000
    async with database.sessions.begin() as session:
        extension = await session.get(AgentRun, claim.internal_id)
        assert extension is not None
        # 合成旧上限处的已用计数，无需真实发送成百次请求来验证新额度。
        extension.model_calls = previous_model_calls
        extension.tool_calls = previous_tool_calls
        extension.tokens_reserved = previous_tokens
        extension.execution_seconds = 1800
    budget = AgentBudget(database, claim, fixed)
    deadline = await budget.start()
    assert deadline is None
    await budget.reserve_tool()
    calls = 0

    async def completion(request: httpx.Request) -> httpx.Response:
        """内存HTTP替身读取真实SDK载荷；验证请求发出前已有持久预留。"""
        nonlocal calls
        calls += 1
        assert request.url == httpx.URL(f"https://{offline_endpoint_ip}/v1/chat/completions")
        assert request.headers["host"] == "model.invalid"
        payload = TypeAdapter(dict[str, JsonValue]).validate_json(request.content)
        assert payload.get("max_completion_tokens", payload.get("max_tokens")) == config.model.max_tokens
        async with database.sessions() as session:
            usage = await usage_by_uid(session, claim.run_id, previous_model_calls + 1)
            assert usage is not None and usage.outcome == ModelRequestOutcome.RESERVED
            assert fixed.model.max_tokens < usage.reserved_tokens <= fixed.execution.max_tokens - previous_tokens
            extension = await session.get(AgentRun, claim.internal_id)
            assert extension is not None
            assert extension.model_calls == previous_model_calls + 1
            assert extension.tool_calls == previous_tool_calls + 1
            assert extension.tokens_reserved == previous_tokens + usage.reserved_tokens
        return httpx.Response(
            200,
            json={
                "id": "synthetic", "object": "chat.completion", "created": 1, "model": "fake",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(completion)) as client:
        gateway = ModelGateway(RuntimeAssetAccess(database, settings, claim), claim, fixed, client)
        model = await gateway.model(budget)
        result = await model.ainvoke([HumanMessage(content="合成token预算验证")])
        assert result.content == "ok" and calls == 1
    async with database.sessions() as session:
        usage = await usage_by_uid(session, claim.run_id, previous_model_calls + 1)
        assert usage is not None and usage.outcome == ModelRequestOutcome.SUCCEEDED
        assert usage.reported_total_tokens == 8 and usage.settled
        extension = await session.get(AgentRun, claim.internal_id)
        assert extension is not None and extension.tokens_reserved == previous_tokens + 8


@pytest.mark.parametrize("variant,expected_seconds", [("new", None), ("legacy", 120)])
async def test_http_accept_and_resume_keep_fixed_runtime_deadline(
    core: AgentEnvironment, variant: str, expected_seconds: int | None
) -> None:
    """真实HTTP受理和拒绝中断后的恢复读取固定时限，不套用旧1800秒上限。"""
    database, settings, actor = core
    config = AgentConfig.for_creation() if variant == "new" else AgentConfig()
    profile_id = await model_draft(core, config)
    async with database.sessions() as session:
        await AgentProfileService(session, settings).publish(profile_id, 1, actor)
    token = await human_access_token(database, settings, actor)
    app = create_app(settings)
    app.state.database = database
    runs = RunService(database, settings)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://testserver",
        headers={"Authorization": f"Bearer {token}"},
    ) as client:
        thread = await client.post("/admin/riskcenter/agent-threads", json={"profile_id": profile_id})
        assert thread.status_code == 201
        accepted = await client.post(
            f"/admin/riskcenter/agent-threads/{thread.json()['id']}/messages",
            json={"content": "合成时限验证", "idempotency_key": new_id()},
        )
        assert accepted.status_code == 202
        run_id = accepted.json()["id"]
        run = await runs.get(run_id, actor)
        if expected_seconds is None:
            assert run.deadline is None
        else:
            assert abs((run.deadline - run.created_at).total_seconds() - expected_seconds) < 2
        claim = await runs.claim(run_id, kind="AGENT")
        assert claim is not None
        writer = AgentWriterService(database)
        await writer.begin(claim, config)
        await runs.pause(claim, {"interrupts": []})
        assert await writer.confirm_stopped(claim)
        async with database.sessions() as session:
            before_resume = await database_now(session)
        resumed = await client.post(
            f"/admin/riskcenter/agent-runs/{run_id}/resume", json={"decision": "reject"}
        )
        assert resumed.status_code == 200 and resumed.json()["status"] == "QUEUED"
        reread = await runs.get(run_id, actor)
        if expected_seconds is None:
            assert reread.deadline is None
        else:
            assert expected_seconds <= (reread.deadline - before_resume).total_seconds() < expected_seconds + 5
        resumed_claim = await runs.claim(run_id, kind="AGENT")
        assert resumed_claim is not None
        fixed = AgentConfigLoader.load(resumed_claim.bundle["config"]).config
        deadline = await AgentBudget(database, resumed_claim, fixed).start()
        if expected_seconds is None:
            assert deadline is None
        else:
            assert expected_seconds - 5 < (deadline - aware(utcnow())).total_seconds() < expected_seconds + 1


async def test_dead_writer_recovery_preserves_large_remaining_budget_and_usage(
    core: AgentEnvironment,
) -> None:
    """真实子进程登记后强制退出；核验死亡证明并保留超过旧上限的剩余时限和计数。"""
    database, settings, actor = core
    config = AgentConfig.for_creation()
    config.execution.timeout_seconds = 86400
    profile_id = await model_draft(core, config)
    run = await accept_draft(core, profile_id)
    child_source = """
import asyncio
import os
import sys
from sqlalchemy.engine import make_url
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.models import load_models
from agent_platform.modules.agents.config_loader import AgentConfigLoader
from agent_platform.modules.agents.writer import AgentWriterService
from agent_platform.adapters.agent_runtime.budget import AgentBudget
from agent_platform.modules.runs.service import RunService

async def main():
    settings = Settings(_env_file=None)
    url = make_url(settings.database_url)
    assert url.host == '127.0.0.1' and url.port == int(os.environ['AGENT_PLATFORM_TEST_MYSQL_PORT'])
    load_models()
    database = Database(settings)
    try:
        claim = await RunService(database, settings).claim(sys.argv[1], kind='AGENT')
        assert claim is not None
        config = AgentConfigLoader.load(claim.bundle['config']).config
        await AgentBudget(database, claim, config).start()
        await AgentWriterService(database).begin(claim, config)
        print('registered', flush=True)
        await asyncio.Event().wait()
    finally:
        await database.close()
asyncio.run(main())
"""
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", child_source, run.uid,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        assert process.stdout is not None
        assert await asyncio.wait_for(process.stdout.readline(), 15) == b"registered\n"
        process.kill()
        assert await asyncio.wait_for(process.wait(), 5) != 0
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    async with database.sessions.begin() as session:
        extension = await session.get(AgentRun, run.id)
        assert extension is not None
        extension.execution_seconds = 1801
        extension.model_calls, extension.tool_calls, extension.tokens_reserved = 101, 201, 1000001
    operator = await persisted_actor(
        database,
        ActorFixtureOptions(tenant_id=actor.tenant_id, username="budget-recovery-admin", is_admin=True),
    )
    before_recovery = utcnow()
    recovered = await AgentRecoveryService(database, settings).recover(
        RecoverAgentCommand(
            run_id=run.uid, expected_attempt=1, action="resume", reason="合成24小时运行死亡写入者恢复"
        ),
        operator,
    )
    assert recovered["status"] == "QUEUED"
    assert recovered["proof"] in {"PROCESS_ABSENT", "PID_REUSED"}
    reread = await RunService(database, settings).get(run.uid, actor)
    assert 84000 < (reread.deadline - before_recovery).total_seconds() < 84600
    async with database.sessions() as session:
        extension = await session.get(AgentRun, run.id)
        assert extension is not None and extension.writer_stopped
        assert extension.execution_seconds >= 1801
        assert (extension.model_calls, extension.tool_calls, extension.tokens_reserved) == (101, 201, 1000001)
