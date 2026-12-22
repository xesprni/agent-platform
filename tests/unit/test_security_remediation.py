"""覆盖强制 2FA、账号锁定、日志脱敏和指标采集的访问边界。"""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from cryptography.fernet import Fernet

from agent_platform.api.app import create_app
from agent_platform.api.dependencies import get_session
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import new_id
from agent_platform.entrypoints.signing_key_init import initialize_key
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.service import IdentityService
from agent_platform.modules.identity.session_contracts import AuthLimits, AuthMethod, FactorProof
from agent_platform.modules.identity.session_models import AuthSession
from agent_platform.modules.identity.session_service import SessionService
from agent_platform.modules.identity.tokens import ConsoleTokens
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.observability.contracts import MetricName, ProcessRole
from agent_platform.shared.observability.registry import ProcessMetrics
from agent_platform.shared.request_context import request_trace_id


@pytest.fixture
def auth_settings(tmp_path):
    """仅隔离测试目录生成RSA密钥，不读取生产配置。"""
    private, public = tmp_path / "private.pem", tmp_path / "public.pem"
    initialize_key(private, public)
    return Settings(
        _env_file=None,
        secret_key="isolated-policy-test-" * 3,
        credential_key=Fernet.generate_key().decode(),
        jwt_private_key_file=str(private),
        jwt_public_key_file=str(public),
    )


def person():
    return Identity(
        id=1,
        uid=new_id(),
        tenant_id="default",
        username="isolated",
        kind="human",
        enabled=True,
        is_admin=False,
        permissions=[],
        credential_state="READY",
        credential_epoch=1,
        auth_failure_count=0,
    )


@pytest.mark.asyncio
async def test_third_combined_failure_locks_and_revokes_sessions(auth_settings):
    identity = person()
    records = []
    db = SimpleNamespace(execute=AsyncMock(), add=records.append)
    service = SessionService(db, auth_settings)
    now = datetime(2026, 11, 17)
    for attempt in range(1, 4):
        await service.authentication_failed(identity, now)
        assert identity.auth_failure_count == attempt
        if attempt < 3:
            assert identity.locked_until is None and identity.credential_epoch == 1
    assert identity.locked_until == now + timedelta(seconds=900)
    assert identity.credential_epoch == 2
    assert db.execute.await_count == 3
    assert records[-1].action == "auth.account.locked"


@pytest.mark.asyncio
async def test_expired_failure_window_starts_new_budget(auth_settings):
    identity = person()
    now = datetime(2026, 11, 17)
    identity.auth_failure_window_start = now - timedelta(seconds=300)
    identity.auth_failure_count = 2
    service = SessionService(
        SimpleNamespace(execute=AsyncMock(), add=lambda _: None), auth_settings
    )
    await service.authentication_failed(identity, now)
    assert identity.auth_failure_count == 1 and identity.locked_until is None


@pytest.mark.asyncio
async def test_absent_second_factor_never_satisfies_sensitive_proof(auth_settings):
    service = SessionService(SimpleNamespace(), auth_settings)
    service._factor = AsyncMock(return_value=None)
    with pytest.raises(DomainError) as error:
        await service._proof(person(), FactorProof(), datetime(2026, 11, 17))
    assert error.value.code == "MFA_REQUIRED"


@pytest.mark.asyncio
@pytest.mark.parametrize("enrollment", [False, True])
async def test_password_session_has_no_business_identity(auth_settings, monkeypatch, enrollment):
    identity = person()
    now = datetime.now(UTC).replace(tzinfo=None)
    row = AuthSession(
        uid=new_id(),
        identity_id=1,
        tenant_id="default",
        credential_epoch=1,
        created_at=now,
        auth_time=now,
        auth_methods=[AuthMethod.PASSWORD],
        expires_at=now + timedelta(minutes=5),
    )
    db = SimpleNamespace(scalar=AsyncMock(side_effect=[identity, row, None, None]))
    import agent_platform.modules.identity.service as module

    monkeypatch.setattr(module, "database_now", AsyncMock(return_value=now))
    codec = ConsoleTokens(auth_settings)
    token = codec.encode(
        codec.claims(sub=identity.uid, sid=row.uid, epoch=1, now=now, expires=row.expires_at)
    )
    if enrollment:
        actor = await IdentityService(db, auth_settings).authenticate(token, allow_enrollment=True)
        assert not actor.permissions and not actor.is_admin and actor.id == identity.uid
    else:
        with pytest.raises(DomainError) as error:
            await IdentityService(db, auth_settings).authenticate(token)
        assert error.value.code == "MFA_REQUIRED"


@pytest.mark.asyncio
async def test_valid_two_factor_session_keeps_authorized_identity(auth_settings, monkeypatch):
    identity = person()
    now = datetime.now(UTC).replace(tzinfo=None)
    row = AuthSession(
        uid=new_id(),
        identity_id=1,
        tenant_id="default",
        credential_epoch=1,
        created_at=now,
        auth_time=now,
        auth_methods=[AuthMethod.PASSWORD, AuthMethod.TOTP],
        expires_at=now + timedelta(minutes=5),
    )
    db = SimpleNamespace(scalar=AsyncMock(side_effect=[identity, row, 1, 1]))
    import agent_platform.modules.identity.service as module

    monkeypatch.setattr(module, "database_now", AsyncMock(return_value=now))
    codec = ConsoleTokens(auth_settings)
    token = codec.encode(
        codec.claims(sub=identity.uid, sid=row.uid, epoch=1, now=now, expires=row.expires_at)
    )
    actor = await IdentityService(db, auth_settings).authenticate(token)
    assert actor.id == identity.uid and actor.permissions


@pytest.mark.asyncio
async def test_auth_audit_retains_current_trace(auth_settings):
    records = []
    service = SessionService(SimpleNamespace(add=records.append), auth_settings)
    token = request_trace_id.set("isolated-linked-request")
    try:
        service.event(person(), "auth.login")
    finally:
        request_trace_id.reset(token)
    assert records[0].trace_id == "isolated-linked-request"


@pytest.mark.asyncio
async def test_url_logging_keeps_distinct_paths_without_query_secrets(auth_settings, caplog):
    app = create_app(auth_settings)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://isolated"
    ) as client:
        for path in ["/unmatched-one?token=never-log-this-value", "/unmatched-two", "/health/live"]:
            await client.get(path)
    events = [json.loads(x.message) for x in caplog.records if x.name == "agent_platform.http"]
    assert [x["path"] for x in events] == ["/unmatched-one", "/unmatched-two", "/health/live"]
    assert "never-log-this-value" not in caplog.text


@pytest.mark.asyncio
async def test_large_anonymous_body_rejected_before_full_consumption(auth_settings):
    app = create_app(auth_settings)
    consumed = 0

    async def body():
        nonlocal consumed
        first = b'{"name":"isolated"}'
        consumed += len(first)
        yield first
        for _ in range(64):
            chunk = b" " * 65536
            consumed += len(chunk)
            yield chunk

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://isolated"
    ) as client:
        result = await client.post(
            "/admin/riskcenter/policies",
            content=body(),
            headers={"Content-Type": "application/json"},
        )
    assert result.status_code == 413
    assert consumed < 4 * 1024 * 1024


@pytest.mark.asyncio
async def test_anonymous_scrape_exposes_samples_and_management_still_requires_login(auth_settings):
    app = create_app(auth_settings)
    app.dependency_overrides[get_session] = lambda: AsyncMock()
    app.state.runtime = SimpleNamespace(
        metrics=ProcessMetrics(role=ProcessRole.API, instrumented=frozenset(MetricName))
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://isolated"
    ) as client:
        await client.get("/health/live")
        response = await client.get("/metrics")
        assert response.status_code == 200
        assert "agent_platform_metrics_enabled 1.0" in response.text
        assert "agent_platform_http_requests_total" in response.text
        assert 'route="/health/live"' in response.text
        assert "agent_platform_http_request_duration_seconds_bucket" in response.text
        management = await client.get("/admin/riskcenter/system/components")
        assert management.status_code == 401
        assert management.json()["error"]["code"] == "UNAUTHENTICATED"
        assert (await client.get("/docs")).status_code == 404
    assert AuthLimits.FAILURE_LIMIT == 3 and AuthLimits.LOCK_SECONDS == 900


@pytest.mark.asyncio
async def test_probe_stream_rejects_large_raw_response_and_closes():
    """真实HTTPX流式协议，不把大响应读入Response.content。"""
    from agent_platform.modules.connections.probe import ConnectionProbeLimits, _probe_resource

    closed = False
    consumed = 0

    class Source(httpx.AsyncByteStream):
        async def __aiter__(self):
            nonlocal consumed
            for _ in range(64):
                consumed += 65536
                yield b"x" * 65536

        async def aclose(self):
            nonlocal closed
            closed = True

    async def handler(request):
        assert request.headers["accept-encoding"] == "identity"
        return httpx.Response(200, stream=Source())

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://isolated"
    ) as client:
        resource = SimpleNamespace(redis=None, producer=None, engine=None, client=client)
        with pytest.raises(DomainError) as error:
            await _probe_resource(resource)
    assert error.value.code == "CONNECTION_TEST_RESPONSE_TOO_LARGE"
    assert closed and consumed <= ConnectionProbeLimits.MAX_RESPONSE_BYTES + 65536


@pytest.mark.asyncio
async def test_slow_body_hits_total_read_deadline(auth_settings):
    """总读取期限约束等待后续正文，不延长每一块的新预算。"""
    import asyncio

    app = create_app(auth_settings.model_copy(update={"request_body_timeout_seconds": 0.01}))

    async def body():
        yield b'{"name":"'
        await asyncio.sleep(0.04)
        yield b'isolated"}'

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://isolated"
    ) as client:
        response = await client.post(
            "/admin/riskcenter/policies",
            content=body(),
            headers={"Content-Type": "application/json"},
        )
    assert response.status_code == 408
    assert response.json()["error"]["code"] == "REQUEST_BODY_TIMEOUT"


@pytest.mark.asyncio
async def test_removed_namespaces_do_not_fall_back_to_business_routes(auth_settings):
    app = create_app(auth_settings)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://isolated"
    ) as client:
        assert (await client.post("/v1/auth/login", json={})).status_code == 404
        assert (await client.get("/openapi/evaluations")).status_code == 404
    operations = app.openapi()["paths"]
    assert "/admin/riskcenter/auth/login" in operations
    assert "/rpc-api/riskcenter/evaluations" in operations
    assert not any(path.startswith("/v1/") or path.startswith("/openapi/") for path in operations)
