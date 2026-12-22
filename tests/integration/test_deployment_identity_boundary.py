"""双部署共享数据库和签名配置时，凭据仍只能在所属部署完成认证或消费。"""

import base64
import os
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

import jwt
import pytest
from httpx import ASGITransport, AsyncClient
from identity_fixtures import enroll_test_account
from sqlalchemy import func, select

from agent_platform.api.app import create_app
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.modules.identity.challenges import ChallengeService
from agent_platform.modules.identity.constants import AuthorizationMode, CredentialState
from agent_platform.modules.identity.csrf import BrowserSecurity
from agent_platform.modules.identity.models import ApiKey, Identity
from agent_platform.modules.identity.otp import OtpProvider
from agent_platform.modules.identity.passwords import PasswordAuthenticator
from agent_platform.modules.identity.schemas import LoginCommand, Permission
from agent_platform.modules.identity.session_contracts import (
    AuthLimits,
    ChallengePurpose,
    MfaRequired,
    SessionGrant,
)
from agent_platform.modules.identity.session_models import (
    AuthSession,
    IdentityChallenge,
    MfaFactor,
    RefreshCredential,
)
from agent_platform.modules.identity.session_service import SessionService
from agent_platform.modules.identity.tokens import opaque_digest
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration
PASSWORD = "isolated-deployment-boundary-password-42"
ORIGIN = "https://boundary.example"


@dataclass(frozen=True)
class DeploymentPerson:
    """由测试配置固定的部署及其真实人工身份。"""

    settings: Settings
    internal_id: int
    uid: str


@dataclass(frozen=True)
class DeploymentBoundary:
    """同库、同密钥的两个部署，确保拒绝依据租户而非碰巧不同的签名。"""

    database: Database
    first: DeploymentPerson
    second: DeploymentPerson


@pytest.fixture
async def deployment_boundary() -> AsyncIterator[DeploymentBoundary]:
    env_file = os.environ.get("AGENT_PLATFORM_ACCOUNT_QA_ENV_FILE")
    if not env_file:
        pytest.skip("需要显式AGENT_PLATFORM_ACCOUNT_QA_ENV_FILE隔离MySQL配置")
    settings = Settings(
        _env_file=env_file,
        bootstrap_tenant_id=f"boundary-a-{new_id()}",
        legacy_jwt_enabled=True,
        legacy_api_keys_enabled=True,
        auth_cookie_secure=False,
        auth_trusted_origins=[ORIGIN],
    )
    foreign = settings.model_copy(update={"bootstrap_tenant_id": f"boundary-b-{new_id()}"})
    database = Database(settings)
    digest = await PasswordAuthenticator(settings).hash(PASSWORD)
    people = []
    async with database.sessions.begin() as session:
        for configured in (settings, foreign):
            identity = Identity(
                tenant_id=configured.bootstrap_tenant_id,
                username="person",
                kind="human",
                is_admin=False,
                authz_mode=AuthorizationMode.SIMPLE,
                permissions=[],
                password_hash=digest,
            )
            session.add(identity)
            await session.flush()
            people.append(DeploymentPerson(configured, identity.id, identity.uid))
    try:
        yield DeploymentBoundary(database, people[0], people[1])
    finally:
        await database.close()


@asynccontextmanager
async def client_for(database: Database, settings: Settings) -> AsyncIterator[AsyncClient]:
    """真实ASGI协议链，数据库与签名配置均复用明确的隔离QA。"""
    app = create_app(settings)
    app.state.database = database
    async with AsyncClient(transport=ASGITransport(app), base_url=ORIGIN) as client:
        yield client


async def login_grant(database: Database, person: DeploymentPerson) -> SessionGrant:
    """服务端正常密码登录用于构造真实sid和刷新代数，不替换Actor依赖。"""
    async with database.sessions() as session:
        result = await SessionService(session, person.settings).login(
            LoginCommand(
                username="person",
                password=PASSWORD,
                tenant_id=person.settings.bootstrap_tenant_id,
            )
        )
    assert isinstance(result, SessionGrant)
    return result


@pytest.mark.parametrize("kind", ["modern", "legacy", "internal_bzk"])
async def test_bearer_credentials_are_bound_to_deployment(
    deployment_boundary: DeploymentBoundary, kind: Literal["modern", "legacy", "internal_bzk"]
) -> None:
    """两个部署互拒对方凭据；所属部署的管理接口仅允许已完成双因素认证的人工会话。"""
    qa = deployment_boundary
    for own, other in ((qa.first, qa.second), (qa.second, qa.first)):
        if kind == "modern":
            grant = await enroll_test_account(
                qa.database, own.settings,
                LoginCommand(username="person", password=PASSWORD, tenant_id=own.settings.bootstrap_tenant_id),
            )
            token = grant.response.access_token
        elif kind == "legacy":
            now = datetime.now(UTC)
            token = jwt.encode(
                {
                    "sub": own.uid,
                    "iat": now,
                    "exp": now + timedelta(minutes=5),
                    "iss": "agent-platform",
                    "aud": "agent-platform-api",
                },
                own.settings.secret_key.get_secret_value(),
                algorithm="HS256",
            )
        else:
            token = "agp_" + secrets.token_urlsafe(32)
            async with qa.database.sessions.begin() as session:
                machine = Identity(
                    tenant_id=own.settings.bootstrap_tenant_id,
                    username="internal-machine",
                    kind="service",
                    service_purpose="internal",
                    is_admin=False,
                    authz_mode=AuthorizationMode.LEGACY,
                    permissions=[Permission.READ],
                )
                session.add(machine)
                await session.flush()
                session.add(ApiKey(identity_id=machine.id, token_hash=opaque_digest(token)))
        headers = {"Authorization": f"Bearer {token}"}
        async with client_for(qa.database, other.settings) as client:
            assert (await client.get("/admin/riskcenter/policies", headers=headers)).status_code == 401
        async with client_for(qa.database, own.settings) as client:
            own_response = await client.get("/admin/riskcenter/policies", headers=headers)
            if kind == "modern":
                assert own_response.status_code == 200
            else:
                expected = "MFA_REQUIRED" if kind == "legacy" else "HUMAN_REQUIRED"
                assert own_response.status_code == 403 and own_response.json()["error"]["code"] == expected


async def refresh_request(client: AsyncClient) -> int:
    """通过真实Cookie和有效本源CSRF到达刷新用例。"""
    csrf = (await client.get("/admin/riskcenter/auth/csrf")).json()["csrf_token"]
    response = await client.post(
        "/admin/riskcenter/auth/refresh", headers={"Origin": ORIGIN, "X-CSRF-Token": csrf}
    )
    return response.status_code


async def test_cross_deployment_refresh_cannot_rotate_or_revoke_foreign_session(
    deployment_boundary: DeploymentBoundary,
) -> None:
    """未消费和已消费的外部署refresh均拒绝，不能生成后继或触发family撤销。"""
    qa = deployment_boundary
    grant = await login_grant(qa.database, qa.first)
    async with client_for(qa.database, qa.second.settings) as foreign:
        foreign.cookies.set(BrowserSecurity(qa.second.settings).refresh_cookie, grant.refresh_token)
        assert await refresh_request(foreign) == 401
        async with qa.database.sessions() as session:
            credential = await session.scalar(
                select(RefreshCredential).where(
                    RefreshCredential.token_hash == opaque_digest(grant.refresh_token)
                )
            )
            assert credential is not None and credential.consumed_at is None
            row = await session.get(AuthSession, credential.session_id)
            identity = await session.get(Identity, qa.first.internal_id)
            assert row is not None and row.revoked_at is None
            assert identity is not None and identity.credential_epoch == row.credential_epoch == 1
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(RefreshCredential)
                    .where(RefreshCredential.session_id == row.id)
                )
                == 1
            )
        async with client_for(qa.database, qa.first.settings) as own:
            own.cookies.set(BrowserSecurity(qa.first.settings).refresh_cookie, grant.refresh_token)
            assert await refresh_request(own) == 200
            # 原代已经真实消费，错部署仍不能借重放撤销已轮换的原会话。
            assert await refresh_request(foreign) == 401
            assert (
                await own.get(
                    "/admin/riskcenter/auth/me",
                    headers={"Authorization": f"Bearer {grant.response.access_token}"},
                )
            ).status_code == 200
        async with qa.database.sessions() as session:
            row = await session.scalar(
                select(AuthSession).where(AuthSession.identity_id == qa.first.internal_id)
            )
            assert row is not None and row.revoked_at is None
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(RefreshCredential)
                    .where(RefreshCredential.session_id == row.id)
                )
                == 2
            )


async def test_mfa_login_challenge_cannot_cross_deployments(
    deployment_boundary: DeploymentBoundary,
) -> None:
    """正确OTP在外部署不消耗挑战/因子/epoch，随后仍可在所属部署正常登录。"""
    qa = deployment_boundary
    encrypted, secret, _ = OtpProvider(qa.first.settings).enroll("person")
    async with qa.database.sessions.begin() as session:
        session.add(
            MfaFactor(
                tenant_id=qa.first.settings.bootstrap_tenant_id,
                identity_id=qa.first.internal_id,
                encrypted_secret=encrypted,
            )
        )
    async with qa.database.sessions() as session:
        challenge = await SessionService(session, qa.first.settings).login(
            LoginCommand(
                username="person",
                password=PASSWORD,
                tenant_id=qa.first.settings.bootstrap_tenant_id,
            )
        )
    assert isinstance(challenge, MfaRequired)
    code = (
        OtpProvider(qa.first.settings)
        ._totp(base64.b32decode(secret))
        .generate(int(datetime.now(UTC).timestamp()))
        .decode()
    )
    command = {"challenge_token": challenge.challenge_token, "code": code}
    async with client_for(qa.database, qa.second.settings) as foreign:
        assert (await foreign.post("/admin/riskcenter/auth/mfa/verify", json=command)).status_code == 401
    async with qa.database.sessions() as session:
        row = await session.scalar(
            select(IdentityChallenge).where(
                IdentityChallenge.token_hash == opaque_digest(challenge.challenge_token)
            )
        )
        factor = await session.scalar(
            select(MfaFactor).where(MfaFactor.identity_id == qa.first.internal_id)
        )
        identity = await session.get(Identity, qa.first.internal_id)
        assert row is not None and row.consumed_at is None and row.remaining_attempts == AuthLimits.MAX_ATTEMPTS
        assert factor is not None and factor.last_used_step == -1
        assert identity is not None and identity.credential_epoch == 1
        assert (
            await session.scalar(
                select(func.count())
                .select_from(AuthSession)
                .where(AuthSession.identity_id == qa.first.internal_id)
            )
            == 0
        )
    async with client_for(qa.database, qa.first.settings) as own:
        assert (await own.post("/admin/riskcenter/auth/mfa/verify", json=command)).status_code == 200


@pytest.mark.parametrize("purpose", [ChallengePurpose.ACTIVATION, ChallengePurpose.PASSWORD_RESET])
async def test_password_challenge_consumption_is_bound_to_deployment(
    deployment_boundary: DeploymentBoundary, purpose: ChallengePurpose
) -> None:
    """受限激活/重置凭据不能在另一部署改密、提升epoch或撤销原会话。"""
    qa = deployment_boundary
    await login_grant(qa.database, qa.first)
    async with qa.database.sessions.begin() as session:
        identity = await session.get(Identity, qa.first.internal_id)
        assert identity is not None
        digest = identity.password_hash
        identity.credential_state = (
            CredentialState.INVITED
            if purpose == ChallengePurpose.ACTIVATION
            else CredentialState.RESET_REQUIRED
        )
        issued = await ChallengeService(session, qa.first.settings).issue(identity, purpose)
    path = (
        "/admin/riskcenter/auth/activate" if purpose == ChallengePurpose.ACTIVATION else "/admin/riskcenter/auth/reset-password"
    )
    command = {"token": issued.token, "new_password": PASSWORD + "-changed"}
    async with client_for(qa.database, qa.second.settings) as foreign:
        assert (await foreign.post(path, json=command)).status_code == 401
    async with qa.database.sessions() as session:
        identity = await session.get(Identity, qa.first.internal_id)
        challenge = await session.scalar(
            select(IdentityChallenge).where(
                IdentityChallenge.token_hash == opaque_digest(issued.token)
            )
        )
        row = await session.scalar(
            select(AuthSession).where(AuthSession.identity_id == qa.first.internal_id)
        )
        assert (
            identity is not None
            and identity.password_hash == digest
            and identity.credential_epoch == 1
        )
        assert challenge is not None and challenge.consumed_at is None
        assert row is not None and row.revoked_at is None
    async with client_for(qa.database, qa.first.settings) as own:
        assert (await own.post(path, json=command)).status_code == 200


async def test_direct_login_cannot_select_foreign_deployment(
    deployment_boundary: DeploymentBoundary,
) -> None:
    """内部认证门面也不能用请求tenant选择别的部署，避免绕过HTTP适配限制。"""
    qa = deployment_boundary
    async with qa.database.sessions() as session:
        with pytest.raises(DomainError) as error:
            await SessionService(session, qa.first.settings).login(
                LoginCommand(
                    username="person",
                    password=PASSWORD,
                    tenant_id=qa.second.settings.bootstrap_tenant_id,
                )
            )
        assert error.value.status_code == 401
    await login_grant(qa.database, qa.first)
