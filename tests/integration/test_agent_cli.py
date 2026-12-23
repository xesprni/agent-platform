"""真实 MySQL、Agent 受理与 Deep Agents 图，仅替换 Podman 进程。"""

import asyncio

import pytest
from sqlalchemy import select

from agent_platform.adapters.agent_cli.process import Invocation
from agent_platform.adapters.agent_cli.runtime import CliRuntime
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
async def connected(environment):
    database, settings, runtime, _, actor = environment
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
    settings.agent_cli.releases[CliId.CODEX].append(CliRelease(version="1.10.0", image_id="2" * 64))
    return receipt, process


async def test_cli_upgrade_preserves_snapshot_and_real_worker(environment, connected):
    database, settings, runtime, persistence, actor = environment
    receipt, process = connected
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
    assert "temporary-key" not in str(run)

    # 显式创建下一版并发布后，新会话才真正切到已升级的镜像。
    async with database.sessions() as session:
        profiles = AgentProfileService(session, settings)
        previous = await profiles.describe(await profiles.get(receipt.profile_id, actor))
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
    receipt, process = connected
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
    receipt, process = connected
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
