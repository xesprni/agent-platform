"""未保存草稿的权限、校验与无持久化探测契约；不代替真实源端验收。"""

from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import ValidationError

from agent_platform.adapters.pools.registry import DefaultPoolFactory, PoolResource
from agent_platform.api.connections.router import test_draft as probe_route
from agent_platform.bootstrap.config import Settings
from agent_platform.modules.connections.inspection import ConnectionInspectionService
from agent_platform.modules.connections.schemas import TestConnectionDraftCommand as DraftCommand
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.shared.contracts import DomainError


def actor(*, allowed=True):
    return Actor(
        id="tester",
        internal_id=1,
        tenant_id="tenant",
        username="tester",
        permissions=frozenset({Permission.CONNECTION_MANAGE}) if allowed else frozenset(),
    )


def command():
    return DraftCommand(
        kind="doris",
        config={"host": "source.invalid", "doris_version": 2},
        credential={"username": "test", "password": "synthetic-secret"},
    )


async def test_draft_releases_auth_transaction_before_probe_without_writes(monkeypatch):
    session = AsyncMock()
    settings = Settings(
        _env_file=None,
        secret_key="test-only-secret-key-12345678901",
        credential_key="test-only-credential-key",
        trusted_ca_dir="/tmp/test-trusted-ca",
    )

    async def probe(snapshot, credential, *, trusted_ca_dir=None, allowed_hosts=None):
        session.rollback.assert_awaited_once()
        assert snapshot.kind == "doris" and snapshot.config.doris_version == 2
        assert snapshot.secret_ref is None
        assert credential.password == "synthetic-secret"
        assert trusted_ca_dir == settings.trusted_ca_dir
        assert allowed_hosts == settings.outbound_host_allowlist
        return {"status": "PASSED", "elapsed_ms": 10}

    monkeypatch.setattr("agent_platform.modules.connections.inspection.probe_connection", probe)
    result = await probe_route(command(), actor(), session, settings)
    assert result.model_dump() == {"status": "PASSED", "elapsed_ms": 10}
    assert [call[0] for call in session.mock_calls] == ["rollback"]
    assert "synthetic-secret" not in repr(command())


async def test_draft_rejects_unauthorized_before_external_probe(monkeypatch):
    probe = AsyncMock()
    monkeypatch.setattr("agent_platform.modules.connections.inspection.probe_connection", probe)
    with pytest.raises(DomainError, match="操作权限"):
        await ConnectionInspectionService.probe_draft(command(), actor(allowed=False))
    probe.assert_not_called()


@pytest.mark.parametrize(
    "value",
    [
        {"kind": "sql", "config": {}},
        {"kind": "sql", "config": {"host": "source.invalid", "doris_version": 2}},
        {"kind": "http", "config": {"base_url": "https://user:secret@example.test"}},
        {"kind": "doris", "config": {"host": "source.invalid"}, "secret_ref": "persisted"},
    ],
)
def test_draft_reuses_endpoint_validation(value):
    with pytest.raises(ValidationError):
        DraftCommand.model_validate(value)


async def test_draft_preserves_safe_probe_failure(monkeypatch):
    probe = AsyncMock(side_effect=DomainError("DORIS_VERSION_MISMATCH", "Doris版本不匹配", 422))
    monkeypatch.setattr("agent_platform.modules.connections.inspection.probe_connection", probe)
    with pytest.raises(DomainError) as error:
        await ConnectionInspectionService.probe_draft(command(), actor())
    assert error.value.code == "DORIS_VERSION_MISMATCH"


@pytest.mark.parametrize("response_status", [200, 503])
async def test_draft_rfc1918_http_probe_enters_real_probe_flow(
    response_status, monkeypatch: pytest.MonkeyPatch
):
    """RFC1918 地址进入真实探针生命周期，失败不泄漏上游响应正文。"""
    requests = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            response_status,
            request=request,
            stream=httpx.ByteStream(b"synthetic-secret"),
        )

    async def create(self, connection, credential, *, cleanup_deadline=None):
        return PoolResource(
            client=httpx.AsyncClient(
                transport=httpx.MockTransport(respond),
                base_url=connection.config.base_url or "",
            )
        )

    monkeypatch.setattr(DefaultPoolFactory, "create", create)
    draft = DraftCommand(kind="http", config={"base_url": "http://10.0.0.10:9030"})
    if response_status == 200:
        result = await ConnectionInspectionService.probe_draft(draft, actor())
        assert result.status == "PASSED" and result.elapsed_ms >= 0
    else:
        with pytest.raises(DomainError) as failure:
            await ConnectionInspectionService.probe_draft(draft, actor())
        assert failure.value.code == "CONNECTION_TEST_FAILED"
        assert "synthetic-secret" not in str(failure.value)
    assert len(requests) == 1 and requests[0].url.host == "10.0.0.10"
