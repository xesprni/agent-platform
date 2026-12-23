"""运行周期的缓存隔离、单次读取和调度批处理回归。"""

import asyncio
import threading
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest
from sqlalchemy.dialects import mysql

from agent_platform.adapters.agent_runtime.grafana import GrafanaMCPClient
from agent_platform.adapters.agent_runtime.mcp import MCPDeadline, MCPRemoteClient
from agent_platform.adapters.agent_runtime.run_mcp import RunMCPSessions
from agent_platform.adapters.pools.registry import Credential, DefaultPoolFactory
from agent_platform.modules.agents import worker
from agent_platform.modules.agents.grafana_mcp import GrafanaDirectoryQuery
from agent_platform.modules.changes.models import Change
from agent_platform.modules.identity import service as identity_service
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.service import IdentityService
from agent_platform.modules.identity.session_contracts import AuthMethod
from agent_platform.modules.identity.session_models import AuthSession
from agent_platform.modules.policies.schemas import ConnectionConfig, ConnectionSnapshot
from agent_platform.modules.runs.schemas import GenericRunCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.shared import network
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest


def test_candidate_fixed_version():
    candidate = Change(bundle={"schema_version": 2})
    assert candidate.schema_version == 2
    candidate.bundle = {"schema_version": 2, "name": "same"}
    with pytest.raises(DomainError):
        candidate.bundle = {"schema_version": 3}
    with pytest.raises(DomainError):
        candidate.schema_version = 3
    assert Change(bundle={"schema_version": True}).schema_version is None
    assert Change(bundle={}).schema_version is None


async def test_scan_shared_version_one_flush_and_replay(monkeypatch):
    snapshot = {"schema_version": 2}
    command = GenericRunCommand(
        kind="RULE",
        mode="DATA_SCAN_EVENT",
        scenario="x",
        request_id="A",
        business_id="b",
        policy_id=str(uuid4()),
        policy_version=1,
        snapshot=snapshot,
        payload={},
    )
    second = command.model_copy(update={"request_id": "B"})
    commands = (command, second)
    actor = Mock(tenant_id="t", internal_id=1, permissions=[])
    service = RunService(Mock(), SimpleNamespace(payload_max_bytes=100000, run_max_attempts=1))
    session = Mock(scalar=AsyncMock(), scalars=AsyncMock(return_value=[]), flush=AsyncMock())
    session.scalar.side_effect = [
        SimpleNamespace(id=5, deleted_at=None, paused=False),
        digest(snapshot),
    ]
    freeze = AsyncMock(return_value=None)
    monkeypatch.setattr(
        "agent_platform.modules.runs.service.database_now",
        AsyncMock(return_value=datetime.now(UTC)),
    )
    monkeypatch.setattr("agent_platform.modules.runs.service.DestinationBindings.freeze", freeze)
    service._record_accepted = Mock()
    await service.accept_scan_batch(session, commands, actor)
    statements = [
        str(c.args[0].compile(dialect=mysql.dialect())) for c in session.scalar.await_args_list
    ]
    assert len(statements) == 2 and "LOCK IN SHARE MODE" in statements[0]
    assert "content_digest" in statements[1] and "bundle" not in statements[1]
    freeze.assert_awaited_once()
    session.flush.assert_awaited_once()
    assert service._record_accepted.call_count == 2
    session.scalars.return_value = [call.args[0] for call in session.add.call_args_list]
    await service.accept_scan_batch(session, commands, actor)
    session.flush.assert_awaited_once()
    with pytest.raises(DomainError, match="同一请求标识"):
        await service.accept_scan_batch(
            session, (command, second.model_copy(update={"payload": {"x": 1}})), actor
        )


async def test_human_session_single_join_and_revocation(monkeypatch):
    now = datetime.now(UTC).replace(tzinfo=None)
    person = Identity(
        id=1,
        uid=str(uuid4()),
        username="name",
        enabled=True,
        kind="human",
        is_admin=False,
        credential_epoch=1,
        credential_state="READY",
        tenant_id="t",
    )
    login = AuthSession(
        uid=str(uuid4()),
        credential_epoch=1,
        auth_methods=[AuthMethod.PASSWORD, AuthMethod.TOTP],
        auth_time=now,
        expires_at=now + timedelta(hours=1),
    )
    claims = SimpleNamespace(
        sub=person.uid,
        sid=login.uid,
        epoch=1,
        exp=(now + timedelta(hours=1)).replace(tzinfo=UTC).timestamp(),
    )
    session = AsyncMock()
    session.execute.return_value = SimpleNamespace(one_or_none=lambda: (person, login, 1, now))
    monkeypatch.setattr(
        identity_service.jwt, "get_unverified_header", lambda token: {"alg": "RS256"}
    )
    monkeypatch.setattr(
        identity_service,
        "ConsoleTokens",
        lambda settings: SimpleNamespace(decode=lambda token: claims),
    )
    settings = SimpleNamespace(bootstrap_tenant_id="t", local_dev_skip_mfa=False)
    service = IdentityService(session, settings)
    assert service.passwords is IdentityService(session, settings).passwords
    assert (await service.authenticate("opaque")).session_id == login.uid
    session.execute.assert_awaited_once()
    session.get.assert_not_awaited()
    session.scalar.assert_not_awaited()
    sql = str(session.execute.await_args.args[0].compile(dialect=mysql.dialect())).lower()
    assert sql.count("left outer join") == 2 and "utc_timestamp" in sql
    assert "password_hash" not in sql
    login.revoked_at = now
    with pytest.raises(DomainError, match="会话已失效"):
        await service.authenticate("opaque")


async def test_checkpoint_input_reads_once(monkeypatch):
    database = Mock()
    session = AsyncMock()
    session.get.return_value = SimpleNamespace(resume_payload=None, recovery_requested=False)
    database.sessions.begin.return_value = AsyncMock()
    database.sessions.begin.return_value.__aenter__.return_value = session
    subject = SimpleNamespace(database=database, runs=AsyncMock())
    snapshot = SimpleNamespace(
        tasks=[], values={"files": {"draft": {}}}, created_at="existing", next=[]
    )
    graph = AsyncMock()
    graph.aget_state.return_value = snapshot
    memory = AsyncMock()
    memory.read.return_value = None
    claim = SimpleNamespace(
        internal_id=1, run_id=str(uuid4()), inputs={"thread_id": "thread", "input": "hi"}, bundle={}
    )
    monkeypatch.setattr(worker.PromptRenderer, "task", Mock(return_value="hello"))
    mount = Mock(return_value={})
    monkeypatch.setattr(worker.SkillFileProjection, "mount", mount)
    await worker.AgentWorker._input(subject, graph, {}, claim, SimpleNamespace(basic=None), memory)
    graph.aget_state.assert_awaited_once_with({})
    assert mount.call_args.args[1] is snapshot.values["files"]


def test_version_cache_is_bounded(monkeypatch):
    lookup = Mock(return_value="1")
    monkeypatch.setattr(worker, "version", lookup)
    worker._installed_version.cache_clear()
    try:
        for _ in range(2):
            assert worker._installed_version("example") == "1"
        lookup.assert_called_once_with("example")
        assert worker._installed_version.cache_info().maxsize == 64
    finally:
        worker._installed_version.cache_clear()


async def test_mcp_disconnect_rebuild_and_no_call_replay(monkeypatch):
    opened = []
    closed = []

    @asynccontextmanager
    async def session(self, *, managed):
        assert managed
        task = asyncio.current_task()
        client = AsyncMock()
        opened.append(client)
        try:
            yield client
        finally:
            assert asyncio.current_task() is task
            closed.append(client)

    monkeypatch.setattr(MCPRemoteClient, "session", session)
    directories = AsyncMock(
        side_effect=[[{"name": "read"}], OSError(), [{"name": "read"}], [{"name": "read"}]]
    )
    monkeypatch.setattr(MCPRemoteClient, "_bounded_directory", directories)
    config = {"id": "c", "allowed_tools": ["read"]}
    client = MCPRemoteClient(config, {}, deadline=MCPDeadline.after(5))
    sessions = RunMCPSessions()
    async with sessions.query(client):
        pass
    async with sessions.query(client):
        assert len(opened) == 2 and len(closed) == 1
    rotated = MCPRemoteClient(config, {"bearer_token": "new"}, deadline=MCPDeadline.after(5))
    with pytest.raises(OSError):
        async with sessions.query(rotated) as directory:
            assert len(opened) == 3
            opened[-1].call_tool.side_effect = OSError()
            await directory.call("read", {})
    opened[-1].call_tool.assert_awaited_once()
    await sessions.close()
    assert closed == opened


async def test_grafana_cache_separates_runs_and_rechecks_authorization(monkeypatch):
    client = GrafanaMCPClient(
        SimpleNamespace(
            grafana_mcp_timeout_seconds=3,
            agent_mcp_timeout_max_seconds=3,
            grafana_mcp_url="https://example.invalid",
            grafana_mcp_enabled=False,
            grafana_mcp_max_concurrency=1,
            payload_max_bytes=10000,
        )
    )
    client.http = Mock()
    client.available = AsyncMock(return_value=True)
    client._directory = AsyncMock(return_value={"a": {"name": "a"}})

    @asynccontextmanager
    async def session(*args):
        yield SimpleNamespace(tools=[])

    monkeypatch.setattr(client, "_query_session", session)
    authorize = AsyncMock(return_value=Mock())
    first, second = Mock(), Mock()
    for snapshots in (first, first, second):
        await client.execute(GrafanaDirectoryQuery(), snapshots, authorize)
    assert client._directory.await_count == 2
    assert authorize.await_count == 3
    authorize.side_effect = DomainError("REVOKED", "已撤权", 403)
    with pytest.raises(DomainError, match="已撤权"):
        await client.execute(GrafanaDirectoryQuery(), first, authorize)


@pytest.mark.parametrize(("lease", "interval"), [(1, 1 / 3), (6, 2), (30, 3), (300, 3)])
async def test_agent_heartbeat_respects_short_leases_and_cancel_latency(monkeypatch, lease, interval):
    """首次续租前的等待受租约和取消响应共同约束，失去执行权后不再续租。"""
    agent = worker.AgentWorker(Mock(), SimpleNamespace(run_lease_seconds=lease), Mock(), Mock())
    claim = Mock()
    sleep = AsyncMock()
    renew = AsyncMock(side_effect=DomainError("STALE_ATTEMPT", "执行权已撤销", 409))
    monkeypatch.setattr(worker.asyncio, "sleep", sleep)
    monkeypatch.setattr(agent.runs, "heartbeat", renew)
    with pytest.raises(DomainError, match="执行权已撤销"):
        await agent._heartbeat(claim)
    sleep.assert_awaited_once_with(interval)
    renew.assert_awaited_once_with(claim)


async def test_tls_built_once_off_loop_dns_failure_blocks_dial(monkeypatch):
    import ssl

    original = ssl.create_default_context
    threads = []

    def build(*args, **kwargs):
        threads.append(threading.get_ident())
        return original(*args, **kwargs)

    monkeypatch.setattr(ssl, "create_default_context", build)
    config = ConnectionConfig(base_url="https://source.test", tls=True)
    resource = await DefaultPoolFactory().create(
        ConnectionSnapshot(id="h", revision=1, kind="http", config=config),
        Credential(generation="x"),
    )
    try:
        assert len(threads) == 1 and threads[0] != threading.get_ident()
        assert resource.websocket_ssl_context is not None
        transport = resource.client._transport
        dial = AsyncMock(return_value=httpx.Response(200))
        monkeypatch.setattr(transport.transport, "handle_async_request", dial)
        resolve = AsyncMock(side_effect=DomainError("SSRF_BLOCKED", "拒绝拨号", 422))
        monkeypatch.setattr(network, "validate_resolved_target", resolve)
        with pytest.raises(DomainError, match="拒绝拨号"):
            await resource.client.get("/")
        dial.assert_not_awaited()
        resolve.side_effect = None
        resolve.return_value = ("10.1.1.1",)
        await resource.client.get("/")
        await resource.client.get("/")
        assert resolve.await_count == 2
        request = dial.await_args.args[0]
        assert (
            request.url.host == "10.1.1.1" and request.extensions["sni_hostname"] == "source.test"
        )
    finally:
        await resource.close()
