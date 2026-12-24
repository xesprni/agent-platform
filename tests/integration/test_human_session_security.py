"""真实ASGI和隔离MySQL验证刷新竞态、固定截止及强制MFA，绝不替换Actor依赖。"""

import asyncio
import base64
import os
from datetime import UTC, datetime, timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from identity_fixtures import enroll_test_account
from sqlalchemy import select

from agent_platform.api.app import create_app
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, database_now, new_id
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.identity.challenges import ChallengeService
from agent_platform.modules.identity.constants import AuthorizationMode, CredentialState
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.otp import OtpProvider
from agent_platform.modules.identity.passwords import PasswordAuthenticator
from agent_platform.modules.identity.schemas import LoginCommand
from agent_platform.modules.identity.service import IdentityService
from agent_platform.modules.identity.session_contracts import (
    AuthLimits,
    ChallengePurpose,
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
PASSWORD = "isolated-session-password-42"


@pytest.fixture
async def human_security():
    """每例随机部署租户与真实ORM身份，复用主流程明确创建的隔离数据库。"""
    env_file = os.environ.get("AGENT_PLATFORM_ACCOUNT_QA_ENV_FILE")
    if not env_file:
        pytest.skip("需要显式AGENT_PLATFORM_ACCOUNT_QA_ENV_FILE隔离MySQL配置")
    settings = Settings(
        _env_file=env_file,
        bootstrap_tenant_id=f"session-{new_id()}",
        auth_cookie_secure=True,
        auth_trusted_origins=["https://console.example"],
    )
    database = Database(settings)
    digest = await PasswordAuthenticator(settings).hash(PASSWORD)
    async with database.sessions.begin() as session:
        identity = Identity(
            tenant_id=settings.bootstrap_tenant_id,
            username="person",
            kind="human",
            authz_mode=AuthorizationMode.SIMPLE,
            is_admin=False,
            permissions=["read"],
            password_hash=digest,
        )
        session.add(identity)
        await session.flush()
        identity_id, identity_uid = identity.id, identity.uid
    app = create_app(settings)
    app.state.database = database
    async with AsyncClient(
        transport=ASGITransport(app), base_url="https://console.example"
    ) as client:
        yield database, settings, client, identity_id, identity_uid
    await database.close()


async def browser_login(client):
    """真实CSRF引导、登录与安全Cookie路径，不跳过认证链。"""
    csrf = (await client.get("/admin/platform/auth/csrf")).json()["csrf_token"]
    response = await client.post(
        "/admin/platform/auth/login",
        json={"username": "person", "password": PASSWORD},
        headers={"Origin": "https://console.example", "X-CSRF-Token": csrf},
    )
    return response


def headers(payload):
    """只在固定可信本源携带身份与CSRF。"""
    return {
        "Origin": "https://console.example",
        "X-CSRF-Token": payload["csrf_token"],
        "Authorization": f"Bearer {payload['access_token']}",
    }


async def test_browser_csrf_cookie_and_revocation(human_security):
    """浏览器缺CSRF拒绝；Cookie不充当Bearer；退出后旧access失效。"""
    _, _, client, _, _ = human_security
    rejected = await client.post(
        "/admin/platform/auth/login",
        json={"username": "person", "password": PASSWORD},
        headers={"Origin": "https://console.example"},
    )
    assert rejected.status_code == 403
    # 省略tenant时使用部署租户；不能误用兼容schema默认的default。
    result = await browser_login(client)
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["expires_in"] == AuthLimits.CHALLENGE_SECONDS
    cookie = result.headers.get_list("set-cookie")[0]
    assert (
        "__Host-ap-refresh=" in cookie
        and "Secure" in cookie
        and "HttpOnly" in cookie
        and "SameSite=strict" in cookie
    )
    assert result.headers["cache-control"] == "no-store"
    assert (await client.get("/admin/platform/auth/me")).status_code == 401
    assert (await client.get("/admin/platform/auth/me", headers=headers(body))).json()["mfa_enabled"] is False
    assert (await client.post("/admin/platform/auth/logout", json={}, headers=headers(body))).status_code == 204
    assert (await client.get("/admin/platform/auth/me", headers=headers(body))).status_code == 401


async def test_pre_upgrade_password_session_uses_original_login_for_enrollment_deadline(human_security):
    """旧版密码会话的长截止不能延长绑定窗口；轮换返回真实剩余期限，超时后重登。"""
    database, settings, client, identity_id, _ = human_security
    limited = (await browser_login(client)).json()
    async with database.sessions.begin() as session:
        row = await session.scalar(select(AuthSession).where(AuthSession.identity_id == identity_id))
        row.created_at -= timedelta(minutes=2)
        row.expires_at = row.created_at + timedelta(hours=48)
        deadline = row.created_at + timedelta(seconds=AuthLimits.CHALLENGE_SECONDS)
    me = await client.get("/admin/platform/auth/me", headers=headers(limited))
    assert me.status_code == 200
    assert datetime.fromisoformat(me.json()["session_expires_at"]).replace(tzinfo=None) == deadline
    refreshed = await client.post("/admin/platform/auth/refresh", json={}, headers=headers(limited))
    assert refreshed.status_code == 200
    renewed = refreshed.json()
    assert datetime.fromisoformat(renewed["session_expires_at"]).replace(tzinfo=None) == deadline
    assert 0 < renewed["expires_in"] <= 180

    async with database.sessions() as session:
        actor = await IdentityService(session, settings).authenticate(
            renewed["access_token"], allow_enrollment=True
        )
    async with database.sessions.begin() as session:
        row = await session.scalar(select(AuthSession).where(AuthSession.identity_id == identity_id))
        row.created_at -= timedelta(minutes=4)
    assert (await client.get("/admin/platform/auth/me", headers=headers(renewed))).status_code == 401
    async with database.sessions() as session:
        # 认证成功后在锁上等待到期的绑定请求也须在服务层重验。
        with pytest.raises(DomainError, match="失效"):
            await SessionService(session, settings).enroll(actor, PASSWORD)
    assert (await client.post(
        "/admin/platform/auth/refresh", json={}, headers=headers(renewed)
    )).status_code == 401


async def enroll_in_browser(client: AsyncClient, settings: Settings, limited: dict) -> dict:
    """用当前浏览器的受限会话完成首次绑定，接收与新会话配套的 Cookie 和 CSRF。"""
    response = await client.post(
        "/admin/platform/auth/mfa/enroll", json={"password": PASSWORD}, headers=headers(limited)
    )
    assert response.status_code == 200, response.text
    pending = response.json()
    totp = OtpProvider(settings)._totp(base64.b32decode(pending["secret"]))
    code = totp.generate(int(datetime.now(UTC).timestamp())).decode()
    confirmed = await client.post(
        "/admin/platform/auth/mfa/confirm",
        json={"enrollment_id": pending["enrollment_id"], "code": code},
        headers=headers(limited),
    )
    assert confirmed.status_code == 200, confirmed.text
    return confirmed.json()


async def test_wrong_current_password_preserves_session_for_correction(human_security):
    """错误旧密码只拒绝本次改密，原会话仍可更正后完成二次验证。"""
    database, settings, client, identity_id, _ = human_security
    limited = (await browser_login(client)).json()
    current = await enroll_in_browser(client, settings, limited)
    session_headers = headers(current)
    rejected = await client.put(
        "/admin/platform/auth/password",
        json={"current_password": "wrong-password", "new_password": "unused-new-password"},
        headers=session_headers,
    )
    assert rejected.status_code == 401
    assert rejected.json()["error"]["code"] == "REAUTHENTICATION_FAILED"
    assert (await client.get("/admin/platform/auth/me", headers=session_headers)).status_code == 200
    async with database.sessions() as session:
        identity = await session.get(Identity, identity_id)
        assert identity.auth_failure_count == 1 and identity.locked_until is None
    corrected = await client.post(
        "/admin/platform/auth/reauthenticate",
        json={"password": PASSWORD, "recovery_code": current["recovery_codes"][0]},
        headers=session_headers,
    )
    assert corrected.status_code == 200, corrected.text
    for expected_code in ("REAUTHENTICATION_FAILED", "INVALID_CREDENTIALS"):
        failed = await client.post(
            "/admin/platform/auth/reauthenticate",
            json={"password": PASSWORD, "recovery_code": "invalid-recovery-code"},
            headers=session_headers,
        )
        assert failed.status_code == 401 and failed.json()["error"]["code"] == expected_code
    assert (await client.get("/admin/platform/auth/me", headers=session_headers)).status_code == 401
    async with database.sessions() as session:
        identity = await session.get(Identity, identity_id)
        assert identity.auth_failure_count == AuthLimits.FAILURE_LIMIT and identity.locked_until


async def test_rotation_fixed_deadline_replay_commits(human_security):
    """过30分钟空闲仍可续期；轮换不延长48小时；重放撤销和审计真实提交。"""
    database, settings, _, identity_id, _ = human_security
    initial = await enroll_test_account(
        database, settings,
        LoginCommand(username="person", password=PASSWORD, tenant_id=settings.bootstrap_tenant_id),
    )
    async with database.sessions.begin() as session:
        row = await session.scalar(
            select(AuthSession).where(AuthSession.uid == initial.response.user.session_id)
        )
        assert row is not None
        original_deadline = row.expires_at
        assert int((row.expires_at - row.created_at).total_seconds()) == 172800
        row.last_seen_at = row.created_at - timedelta(hours=2)
    async with database.sessions() as session:
        rotated = await SessionService(session, settings).refresh(initial.refresh_token)
        assert rotated.response.session_expires_at.replace(tzinfo=None) == original_deadline
    async with database.sessions() as session:
        with pytest.raises(DomainError):
            await SessionService(session, settings).refresh(initial.refresh_token)
    async with database.sessions() as session:
        with pytest.raises(DomainError):
            await IdentityService(session, settings).authenticate(rotated.response.access_token)
        await session.rollback()
        row = await session.scalar(
            select(AuthSession).where(AuthSession.uid == initial.response.user.session_id)
        )
        assert row is not None and row.revoked_at is not None
        event = await session.scalar(
            select(AuditRecord).where(
                AuditRecord.tenant_id == settings.bootstrap_tenant_id,
                AuditRecord.action == "auth.refresh.replay",
            )
        )
        assert event is not None
        credentials = (
            await session.scalars(
                select(RefreshCredential).where(RefreshCredential.session_id == row.id)
            )
        ).all()
        assert len(credentials) == 2 and all(
            item.expires_at == original_deadline for item in credentials
        )
        assert all(initial.refresh_token not in item.token_hash for item in credentials)


async def test_refresh_race_only_one_success_then_family_revoked(human_security):
    """两条真实连接并发消费同代，最多一条后继；重放使整个family失效。"""
    database, settings, _, identity_id, _ = human_security
    async with database.sessions() as session:
        initial = await SessionService(session, settings).login(
            LoginCommand(
                username="person", password=PASSWORD, tenant_id=settings.bootstrap_tenant_id
            )
        )
    assert isinstance(initial, SessionGrant)
    barrier = asyncio.Barrier(2)

    async def rotate():
        async with database.sessions() as session:
            await barrier.wait()
            try:
                return await SessionService(session, settings).refresh(initial.refresh_token)
            except DomainError as exc:
                return exc.code

    results = await asyncio.gather(rotate(), rotate())
    assert sum(isinstance(result, SessionGrant) for result in results) == 1
    async with database.sessions() as session:
        row = await session.scalar(
            select(AuthSession).where(AuthSession.identity_id == identity_id)
        )
        assert row is not None and row.revoked_at
        credentials = (
            await session.scalars(
                select(RefreshCredential).where(RefreshCredential.session_id == row.id)
            )
        ).all()
        assert len(credentials) == 2


async def test_mfa_confirm_challenge_recovery_disable(human_security):
    """未确认不生效；确认撤旧sid；启用后密码不能跳过；恢复码单次消费后可本人关闭。"""
    database, settings, client, identity_id, _ = human_security
    csrf = (await client.get("/admin/platform/auth/csrf")).json()["csrf_token"]
    result = await client.post(
        "/admin/platform/auth/login",
        json={
            "username": "person",
            "password": PASSWORD,
            "tenant_id": settings.bootstrap_tenant_id,
        },
        headers={"Origin": "https://console.example", "X-CSRF-Token": csrf},
    )
    assert result.status_code == 200, result.text
    first = result.json()
    enrollment = await client.post(
        "/admin/platform/auth/mfa/enroll", json={"password": PASSWORD}, headers=headers(first)
    )
    assert enrollment.status_code == 200, enrollment.text
    async with database.sessions() as session:
        assert (
            await session.scalar(select(MfaFactor.id).where(MfaFactor.identity_id == identity_id))
            is None
        )
    pending = enrollment.json()
    otp = OtpProvider(settings)._totp(base64.b32decode(pending["secret"]))
    code = otp.generate(int(datetime.now(UTC).timestamp())).decode()
    confirm = await client.post(
        "/admin/platform/auth/mfa/confirm",
        json={"enrollment_id": pending["enrollment_id"], "code": code},
        headers=headers(first),
    )
    assert confirm.status_code == 200, confirm.text
    enabled = confirm.json()
    assert len(enabled["recovery_codes"]) == 10
    assert (await client.get("/admin/platform/auth/me", headers=headers(first))).status_code == 401
    assert (await client.get("/admin/platform/auth/me", headers=headers(enabled))).json()["mfa_enabled"] is True
    challenge = await client.post(
        "/admin/platform/auth/login",
        json={
            "username": "person",
            "password": PASSWORD,
            "tenant_id": settings.bootstrap_tenant_id,
        },
        headers=headers(enabled),
    )
    assert challenge.status_code == 200 and challenge.json()["next_step"] == "mfa"
    assert "access_token" not in challenge.json()
    wrong = await client.post(
        "/admin/platform/auth/mfa/verify",
        json={"challenge_token": challenge.json()["challenge_token"], "code": code},
        headers=headers(enabled),
    )
    assert wrong.status_code == 401  # 确认绑定消费过的同一步不可再次登录。
    complete = await client.post(
        "/admin/platform/auth/mfa/verify",
        json={
            "challenge_token": challenge.json()["challenge_token"],
            "recovery_code": enabled["recovery_codes"][0],
        },
        headers=headers(enabled),
    )
    assert complete.status_code == 200, complete.text
    current = complete.json()
    missing = await client.post(
        "/admin/platform/auth/reauthenticate", json={"password": PASSWORD}, headers=headers(current)
    )
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "REAUTHENTICATION_FAILED"
    reused = await client.post(
        "/admin/platform/auth/mfa/disable",
        json={"password": PASSWORD, "recovery_code": enabled["recovery_codes"][0]},
        headers=headers(current),
    )
    assert reused.status_code == 401
    disabled = await client.post(
        "/admin/platform/auth/mfa/disable",
        json={"password": PASSWORD, "recovery_code": enabled["recovery_codes"][1]},
        headers=headers(current),
    )
    assert disabled.status_code == 200, disabled.text
    assert (await client.get("/admin/platform/auth/me", headers=headers(current))).status_code == 401
    assert (await client.get("/admin/platform/auth/me", headers=headers(disabled.json()))).json()[
        "mfa_enabled"
    ] is False


async def test_activation_single_consumption_no_login(human_security):
    """限定凭据只能设置密码一次；消费不会意外授予JWT或关闭MFA。"""
    database, settings, client, identity_id, _ = human_security
    async with database.sessions.begin() as session:
        identity = await session.get(Identity, identity_id)
        identity.credential_state = "INVITED"
        challenge = await ChallengeService(session, settings).issue(
            identity, ChallengePurpose.ACTIVATION
        )
    csrf = (await client.get("/admin/platform/auth/csrf")).json()["csrf_token"]
    auth_headers = {"Origin": "https://console.example", "X-CSRF-Token": csrf}
    request = {"token": challenge.token, "new_password": "new-isolated-password-42"}
    completed = await client.post("/admin/platform/auth/activate", json=request, headers=auth_headers)
    assert completed.status_code == 200 and completed.json() == {"completed": True}
    assert "set-cookie" not in completed.headers
    repeated = await client.post("/admin/platform/auth/activate", json=request, headers=auth_headers)
    assert repeated.status_code == 401
    async with database.sessions() as session:
        row = await session.scalar(
            select(IdentityChallenge).where(IdentityChallenge.identity_id == identity_id)
        )
        assert row is not None and row.consumed_at


@pytest.mark.parametrize(
    ("purpose", "state", "action"),
    [
        (ChallengePurpose.ACTIVATION, CredentialState.INVITED, "activate"),
        (ChallengePurpose.PASSWORD_RESET, CredentialState.RESET_REQUIRED, "reset-password"),
    ],
)
async def test_legacy_password_challenge_keeps_original_deadline(
    human_security, purpose, state, action
):
    """旧版签发约一小时前的凭证，仍按已保存的半小时截止拒绝改密。"""
    database, settings, client, identity_id, _ = human_security
    token = new_id()
    async with database.sessions.begin() as session:
        issued_at = await database_now(session) - timedelta(hours=1)
        identity = await session.get(Identity, identity_id)
        identity.credential_state = state
        session.add(
            IdentityChallenge(
                tenant_id=settings.bootstrap_tenant_id,
                identity_id=identity_id,
                purpose=purpose,
                token_hash=opaque_digest(token),
                credential_epoch=identity.credential_epoch,
                expires_at=issued_at + timedelta(minutes=30),
            )
        )
    response = await client.post(
        f"/admin/platform/auth/{action}", json={"token": token, "new_password": PASSWORD}
    )
    assert response.status_code == 401 and response.json()["error"]["code"] == "INVALID_CREDENTIALS"
    async with database.sessions() as session:
        identity = await session.get(Identity, identity_id)
        assert identity.credential_state == state


async def test_cross_tenant_and_legacy_purpose_rejected(human_security):
    """API部署租户固定；新服务应用主体即便有旧key也不能进入管理用途。"""
    database, settings, client, _, _ = human_security
    csrf = (await client.get("/admin/platform/auth/csrf")).json()["csrf_token"]
    other = await client.post(
        "/admin/platform/auth/login",
        json={"username": "person", "password": PASSWORD, "tenant_id": "different"},
        headers={"Origin": "https://console.example", "X-CSRF-Token": csrf},
    )
    assert other.status_code == 401
    async with database.sessions() as session:
        with pytest.raises(DomainError):
            await IdentityService(session, settings).authenticate("opaque-challenge-is-not-bearer")


async def test_browser_refresh_cookie_uses_remaining_fixed_deadline(human_security):
    """接近48小时的会话刷新Cookie只给剩余时长，不再授予完整两天。"""
    database, settings, client, identity_id, _ = human_security
    csrf = (await client.get("/admin/platform/auth/csrf")).json()["csrf_token"]
    result = await client.post(
        "/admin/platform/auth/login",
        json={
            "username": "person",
            "password": PASSWORD,
            "tenant_id": settings.bootstrap_tenant_id,
        },
        headers={"Origin": "https://console.example", "X-CSRF-Token": csrf},
    )
    initial = await enroll_in_browser(client, settings, result.json())
    async with database.sessions.begin() as session:
        row = await session.scalar(
            select(AuthSession).where(AuthSession.identity_id == identity_id, AuthSession.revoked_at.is_(None))
        )
        assert row is not None
        row.created_at -= timedelta(hours=47)
        row.expires_at -= timedelta(hours=47)
        row.last_seen_at = row.created_at
        credentials = (
            await session.scalars(
                select(RefreshCredential).where(RefreshCredential.session_id == row.id)
            )
        ).all()
        for credential in credentials:
            credential.expires_at = row.expires_at
        deadline = row.expires_at
    refreshed = await client.post("/admin/platform/auth/refresh", json={}, headers=headers(initial))
    assert refreshed.status_code == 200, refreshed.text
    assert (
        datetime.fromisoformat(
            refreshed.json()["session_expires_at"].replace("Z", "+00:00")
        ).replace(tzinfo=None)
        == deadline
    )
    refresh_cookie = refreshed.headers.get_list("set-cookie")[0]
    from http.cookies import SimpleCookie

    parsed = SimpleCookie()
    parsed.load(refresh_cookie)
    remaining = int(parsed["__Host-ap-refresh"]["max-age"])
    assert 3500 <= remaining <= 3600


async def test_password_verification_releases_connection_and_rechecks_epoch(
    human_security, monkeypatch
):
    """真实密码校验后并发停用账号，锁内复验拒绝，散列期间没有数据库事务。"""
    database, settings, _, identity_id, _ = human_security
    verified, proceed = asyncio.Event(), asyncio.Event()
    async with database.sessions() as login_session:
        original = PasswordAuthenticator.verify

        async def pause_after_hash(self, value, encoded):
            assert not login_session.in_transaction()
            result = await original(self, value, encoded)
            verified.set()
            await proceed.wait()
            return result

        monkeypatch.setattr(PasswordAuthenticator, "verify", pause_after_hash)
        task = asyncio.create_task(
            SessionService(login_session, settings).login(
                LoginCommand(
                    username="person", password=PASSWORD, tenant_id=settings.bootstrap_tenant_id
                )
            )
        )
        await asyncio.wait_for(verified.wait(), 5)
        async with database.sessions.begin() as session:
            identity = await session.get(Identity, identity_id)
            identity.enabled = False
            identity.credential_epoch += 1
        proceed.set()
        with pytest.raises(DomainError):
            await task
    async with database.sessions() as session:
        assert (
            await session.scalar(
                select(AuthSession.id).where(AuthSession.identity_id == identity_id)
            )
            is None
        )


async def test_refresh_commit_ack_loss_no_automatic_reexecution(human_security, monkeypatch):
    """提交已生效但确认丢失返回未知；不会自动重复消费或返回第二份秘密。"""
    from sqlalchemy.exc import OperationalError

    database, settings, _, identity_id, _ = human_security
    async with database.sessions() as session:
        initial = await SessionService(session, settings).login(
            LoginCommand(
                username="person", password=PASSWORD, tenant_id=settings.bootstrap_tenant_id
            )
        )
    assert isinstance(initial, SessionGrant)
    async with database.sessions() as session:
        real_commit = session.commit
        calls = 0

        async def lost_ack():
            nonlocal calls
            calls += 1
            await real_commit()
            if calls == 2:  # 第一次预算提交，第二次刷新事务提交。
                raise OperationalError(None, None, Exception("synthetic-ack-loss"))

        monkeypatch.setattr(session, "commit", lost_ack)
        with pytest.raises(DomainError) as raised:
            await SessionService(session, settings).refresh(initial.refresh_token)
        assert raised.value.code == "AUTH_RESULT_UNKNOWN" and calls == 2
    async with database.sessions() as session:
        row = await session.scalar(
            select(AuthSession).where(AuthSession.identity_id == identity_id)
        )
        assert row is not None
        credentials = (
            await session.scalars(
                select(RefreshCredential).where(RefreshCredential.session_id == row.id)
            )
        ).all()
        assert len(credentials) == 2 and credentials[0].consumed_at
        with pytest.raises(DomainError):
            await SessionService(session, settings).refresh(initial.refresh_token)


async def test_mcp_verifier_current_sid_and_expiry(human_security):
    """MCP共用管理用途、返回真实exp，登出后重新验证不能使用旧sid。"""
    from agent_platform.entrypoints.mcp.auth import PlatformTokenVerifier

    database, settings, _, _, identity_uid = human_security
    result = await enroll_test_account(
        database, settings,
        LoginCommand(username="person", password=PASSWORD, tenant_id=settings.bootstrap_tenant_id),
    )
    verifier = PlatformTokenVerifier(database, settings)
    access = await verifier.verify_token(result.response.access_token)
    assert access is not None and access.client_id == identity_uid and access.expires_at
    async with database.sessions() as session:
        actor = await IdentityService(session, settings).authenticate(result.response.access_token)
        await SessionService(session, settings).logout(actor)
    assert await verifier.verify_token(result.response.access_token) is None


async def test_old_identity_creation_cannot_bypass_managed_human_invitation(human_security):
    """旧管理员入口不能直接创建带任意权限和密码的新人工身份。"""
    from agent_platform.modules.identity.schemas import Actor, CreateIdentityCommand, Permission

    database, settings, _, identity_id, identity_uid = human_security
    actor = Actor(
        id=identity_uid,
        internal_id=identity_id,
        tenant_id=settings.bootstrap_tenant_id,
        username="person",
        permissions=frozenset({Permission.IDENTITY_MANAGE, Permission.READ}),
    )
    async with database.sessions() as session:
        with pytest.raises(DomainError) as raised:
            await IdentityService(session, settings).create(
                CreateIdentityCommand(
                    username="unmanaged-human",
                    password="no-unmanaged-creation",
                    permissions={Permission.READ},
                ),
                actor,
            )
        assert raised.value.code == "ACCOUNT_INVITATION_REQUIRED"
        assert (
            await session.scalar(
                select(Identity.id).where(
                    Identity.tenant_id == actor.tenant_id, Identity.username == "unmanaged-human"
                )
            )
            is None
        )


async def test_metadata_cleanup_is_bounded_and_keeps_identity_audit(human_security):
    """显式保留窗口回收过期认证元数据，保留身份与已提交安全审计。"""
    from agent_platform.modules.identity.session_maintenance import (
        SessionMaintenanceService,
        SessionRetentionQuery,
    )

    database, settings, _, identity_id, _ = human_security
    async with database.sessions() as session:
        initial = await SessionService(session, settings).login(
            LoginCommand(
                username="person", password=PASSWORD, tenant_id=settings.bootstrap_tenant_id
            )
        )
    assert isinstance(initial, SessionGrant)
    async with database.sessions.begin() as session:
        row = await session.scalar(
            select(AuthSession).where(AuthSession.identity_id == identity_id)
        )
        assert row is not None
        row.expires_at -= timedelta(days=10)
        credentials = (
            await session.scalars(
                select(RefreshCredential).where(RefreshCredential.session_id == row.id)
            )
        ).all()
        for credential in credentials:
            credential.expires_at = row.expires_at
    async with database.sessions.begin() as session:
        assert (
            await SessionMaintenanceService(session).purge(
                SessionRetentionQuery(tenant_id="different", retention_seconds=3600, limit=1)
            )
            == 0
        )
        assert (
            await SessionMaintenanceService(session).purge(
                SessionRetentionQuery(
                    tenant_id=settings.bootstrap_tenant_id, retention_seconds=3600, limit=1
                )
            )
            == 1
        )
    async with database.sessions() as session:
        assert await session.get(Identity, identity_id)
        assert (
            await session.scalar(
                select(AuthSession.id).where(AuthSession.identity_id == identity_id)
            )
            is None
        )
        assert await session.scalar(
            select(AuditRecord.id).where(
                AuditRecord.tenant_id == settings.bootstrap_tenant_id,
                AuditRecord.action == "auth.login",
            )
        )


async def test_account_budget_is_shared_across_connections(human_security):
    """独立连接同时预留同账号预算，MySQL锁保证只有额度内一次被允许。"""
    database, settings, _, _, _ = human_security
    settings = settings.model_copy(update={"auth_account_attempts": 1})
    barrier = asyncio.Barrier(2)

    async def reserve(source):
        async with database.sessions() as session:
            await barrier.wait()
            try:
                await SessionService(session, settings).throttle("same-target-account", source)
                return "accepted"
            except DomainError as exc:
                return exc.code

    assert sorted(await asyncio.gather(reserve("source-a"), reserve("source-b"))) == [
        "AUTH_RATE_LIMITED",
        "accepted",
    ]


@pytest.mark.parametrize("revoke_mode", ["session", "disabled", "expiry"])
async def test_established_sse_rechecks_authentication(human_security, revoke_mode):
    """真实流首帧后撤销sid、停用账号或到达exp，下一轮结束且保留已受理run。

    普通人工固定具备read，旧JSON已不再是撤权入口；停用仍须实时终止已建立流。
    """
    from agent_platform.bootstrap.database import utcnow
    from agent_platform.modules.agents.models import AgentEvent, AgentProfile, AgentRun, AgentThread
    from agent_platform.modules.identity.tokens import ConsoleTokens
    from agent_platform.modules.runs.models import Run, RunStatus

    database, settings, _, identity_id, _ = human_security
    settings = settings.model_copy(update={"agent_stream_recheck_seconds": 1})
    grant = await enroll_test_account(
        database, settings,
        LoginCommand(username="person", password=PASSWORD, tenant_id=settings.bootstrap_tenant_id),
    )
    token = grant.response.access_token
    expiry = None
    if revoke_mode == "expiry":
        codec = ConsoleTokens(settings)
        claims = codec.decode(token)
        expiry = int(datetime.now(UTC).timestamp()) + 2
        token = codec.encode(
            claims.model_copy(update={"iat": expiry - 3, "nbf": expiry - 3, "exp": expiry})
        )
    async with database.sessions.begin() as session:
        profile = AgentProfile(
            tenant_id=settings.bootstrap_tenant_id,
            owner_id=identity_id,
            name="SSE认证验证",
            active_revision=1,
        )
        session.add(profile)
        await session.flush()
        thread = AgentThread(
            tenant_id=settings.bootstrap_tenant_id,
            actor_id=identity_id,
            profile_id=profile.id,
            profile_revision=1,
            title="SSE认证验证",
        )
        run = Run(
            tenant_id=settings.bootstrap_tenant_id,
            client_id=identity_id,
            actor_id=identity_id,
            kind="AGENT",
            scenario="sse-auth",
            request_id=new_id(),
            input_digest="0" * 64,
            bundle_digest="0" * 64,
            bundle={},
            inputs={},
            status=RunStatus.RUNNING,
            deadline=utcnow() + timedelta(minutes=5),
            as_of_time=utcnow(),
            next_attempt_at=utcnow(),
        )
        session.add_all([thread, run])
        await session.flush()
        session.add_all(
            [
                AgentRun(
                    run_id=run.id,
                    thread_id=thread.id,
                    request_key=new_id(),
                    input_digest="0" * 64,
                    profile_revision=1,
                    # 父运行水位与同一事务写入的首帧保持一致，否则流不会发布该事件。
                    event_sequence=1,
                ),
                AgentEvent(
                    run_id=run.id, sequence=1, type="message.delta", payload={"text": "first-frame"}
                ),
            ]
        )
        run_uid, run_id = run.uid, run.id
    app = create_app(settings)
    app.state.database = database
    messages = []
    mutated = False

    async def receive():
        await asyncio.Event().wait()

    async def send(message):
        nonlocal mutated
        messages.append(message)
        if (
            message["type"] == "http.response.body"
            and b"first-frame" in message.get("body", b"")
            and not mutated
        ):
            mutated = True
            if revoke_mode == "expiry":
                assert expiry is not None
                await asyncio.sleep(max(0, expiry - datetime.now(UTC).timestamp()) + 0.01)
            else:
                async with database.sessions.begin() as session:
                    if revoke_mode == "session":
                        row = await session.scalar(
                            select(AuthSession).where(AuthSession.uid == grant.response.user.session_id)
                        )
                        row.revoked_at = utcnow()
                    else:
                        identity = await session.get(Identity, identity_id)
                        identity.enabled = False

    path = f"/admin/platform/agent-runs/{run_uid}/events"
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "https",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"authorization", f"Bearer {token}".encode())],
        "client": ("127.0.0.1", 1234),
        "server": ("console.example", 443),
    }
    await asyncio.wait_for(app(scope, receive, send), 5)
    assert mutated
    assert messages[0]["status"] == 200
    assert messages[-1]["type"] == "http.response.body" and not messages[-1].get("more_body", False)
    async with database.sessions() as session:
        run = await session.get(Run, run_id)
        assert run is not None and run.status == RunStatus.RUNNING


async def test_browser_logout_expired_access_revokes_current_cookie(human_security, monkeypatch):
    """access过期仍凭当前Cookie安全退出，持久撤销后不能由bootstrap恢复登录。"""
    from unittest.mock import AsyncMock

    from agent_platform.modules.identity.session_contracts import SessionRevocation
    from agent_platform.modules.identity.tokens import ConsoleTokens

    notify = AsyncMock()
    monkeypatch.setattr("agent_platform.api.auth.router.login_revocation_handler", lambda _: notify)

    database, settings, client, identity_id, _ = human_security
    initial = (await browser_login(client)).json()
    refresh = client.cookies.get("__Host-ap-refresh")
    assert refresh is not None
    codec = ConsoleTokens(settings)
    claims = codec.decode(initial["access_token"])
    timestamp = int(datetime.now(UTC).timestamp())
    expired = codec.encode(
        claims.model_copy(
            update={
                "iat": timestamp - 3600,
                "nbf": timestamp - 3600,
                "exp": timestamp - 1,
            }
        )
    )
    response = await client.post(
        "/admin/platform/auth/logout",
        json={},
        headers={
            **headers(initial),
            "Authorization": f"Bearer {expired}",
        },
    )
    assert response.status_code == 204
    assert response.content == b""
    assert response.headers["cache-control"] == "no-store"
    cleared = "__Host-ap-refresh" not in client.cookies
    assert cleared
    async with database.sessions() as session:
        row = await session.scalar(
            select(AuthSession).where(AuthSession.identity_id == identity_id)
        )
        assert row is not None and row.revoked_at is not None
        notify.assert_awaited_once_with(
            SessionRevocation(settings.bootstrap_tenant_id, identity_id, row.uid)
        )
        event = await session.scalar(
            select(AuditRecord.id).where(
                AuditRecord.tenant_id == settings.bootstrap_tenant_id,
                AuditRecord.action == "auth.logout",
            )
        )
        assert event is not None
        with pytest.raises(DomainError):
            await SessionService(session, settings).refresh(refresh)


@pytest.mark.parametrize("invalid_proof", ["missing_csrf", "cross_origin"])
async def test_cookie_logout_invalid_browser_proof_does_not_revoke(human_security, invalid_proof):
    """有Cookie而缺CSRF或来源错误时拒绝，不写撤销、不清认证Cookie。"""
    database, _, client, identity_id, _ = human_security
    initial = (await browser_login(client)).json()
    proof = headers(initial)
    proof.pop("Authorization")
    if invalid_proof == "missing_csrf":
        proof.pop("X-CSRF-Token")
    else:
        proof["Origin"] = "https://untrusted.example"
    rejected = await client.post("/admin/platform/auth/logout", json={}, headers=proof)
    assert rejected.status_code == 403
    assert "set-cookie" not in rejected.headers
    async with database.sessions() as session:
        row = await session.scalar(
            select(AuthSession).where(AuthSession.identity_id == identity_id)
        )
        assert row is not None and row.revoked_at is None
        assert (
            await session.scalar(
                select(AuditRecord.id).where(
                    AuditRecord.tenant_id == row.tenant_id, AuditRecord.action == "auth.logout"
                )
            )
            is None
        )


@pytest.mark.parametrize("cookie_state", ["unknown", "expired", "consumed"])
async def test_cookie_logout_unusable_proof_is_idempotent_clear(human_security, cookie_state):
    """未知/过期/已消费旧Cookie仅幂等清除，不撤销当前会话或轮换后的认证。"""
    from agent_platform.modules.identity.tokens import opaque_digest

    database, settings, client, identity_id, _ = human_security
    await browser_login(client)
    refresh = client.cookies.get("__Host-ap-refresh")
    assert refresh is not None
    successor = None
    if cookie_state == "unknown":
        client.cookies.set(
            "__Host-ap-refresh",
            "unknown-logout-cookie-" + new_id(),
            domain="console.example",
            path="/",
        )
    elif cookie_state == "expired":
        async with database.sessions.begin() as session:
            credential = await session.scalar(
                select(RefreshCredential).where(
                    RefreshCredential.token_hash == opaque_digest(refresh)
                )
            )
            assert credential is not None
            credential.expires_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1)
    else:
        async with database.sessions() as session:
            successor = await SessionService(session, settings).refresh(refresh)
    csrf = (await client.get("/admin/platform/auth/csrf")).json()["csrf_token"]
    response = await client.post(
        "/admin/platform/auth/logout",
        json={},
        headers={
            "Origin": "https://console.example",
            "X-CSRF-Token": csrf,
        },
    )
    assert response.status_code == 204 and response.content == b""
    cleared = "__Host-ap-refresh" not in client.cookies
    assert cleared
    async with database.sessions() as session:
        row = await session.scalar(
            select(AuthSession).where(AuthSession.identity_id == identity_id)
        )
        assert row is not None and row.revoked_at is None
        assert (
            await session.scalar(
                select(AuditRecord.id).where(
                    AuditRecord.tenant_id == settings.bootstrap_tenant_id,
                    AuditRecord.action == "auth.logout",
                )
            )
            is None
        )
        if successor is not None:
            authenticated = await IdentityService(session, settings).authenticate(
                successor.response.access_token, allow_enrollment=True
            )
            assert authenticated.internal_id == identity_id


async def test_cookie_logout_deployment_tenant_filters_target(human_security):
    """另一个部署租户的真实Cookie即使通过本源CSRF也不能撤销他人会话。"""
    database, settings, client, _, _ = human_security
    other_tenant = f"logout-other-{new_id()}"
    digest = await PasswordAuthenticator(settings).hash(PASSWORD)
    async with database.sessions.begin() as session:
        identity = Identity(
            tenant_id=other_tenant,
            username="other-person",
            kind="human",
            permissions=["read"],
            password_hash=digest,
        )
        session.add(identity)
        await session.flush()
        other_id = identity.id
    async with database.sessions() as session:
        grant = await SessionService(
            session, settings.model_copy(update={"bootstrap_tenant_id": other_tenant})
        ).login(LoginCommand(username="other-person", password=PASSWORD, tenant_id=other_tenant))
    assert isinstance(grant, SessionGrant)
    client.cookies.set("__Host-ap-refresh", grant.refresh_token, domain="console.example", path="/")
    csrf = (await client.get("/admin/platform/auth/csrf")).json()["csrf_token"]
    response = await client.post(
        "/admin/platform/auth/logout",
        json={},
        headers={
            "Origin": "https://console.example",
            "X-CSRF-Token": csrf,
        },
    )
    assert response.status_code == 204
    async with database.sessions() as session:
        row = await session.scalar(select(AuthSession).where(AuthSession.identity_id == other_id))
        assert row is not None and row.revoked_at is None


async def test_current_cookie_chooses_logout_target_not_other_bearer_or_body(human_security):
    """Cookie是浏览器当前退出唯一目标证明，另一有效Bearer或正文不能选择其他sid。"""
    database, settings, client, identity_id, _ = human_security
    initial = (await browser_login(client)).json()
    digest = await PasswordAuthenticator(settings).hash(PASSWORD)
    async with database.sessions.begin() as session:
        identity = Identity(
            tenant_id=settings.bootstrap_tenant_id,
            username="second-person",
            kind="human",
            permissions=["read"],
            password_hash=digest,
        )
        session.add(identity)
        await session.flush()
        other_id = identity.id
    async with database.sessions() as session:
        other = await SessionService(session, settings).login(
            LoginCommand(
                username="second-person", password=PASSWORD, tenant_id=settings.bootstrap_tenant_id
            )
        )
    assert isinstance(other, SessionGrant)
    response = await client.post(
        "/admin/platform/auth/logout",
        json={"sid": other.response.user.session_id, "tenant_id": "untrusted-request-tenant"},
        headers={**headers(initial), "Authorization": f"Bearer {other.response.access_token}"},
    )
    assert response.status_code == 204
    async with database.sessions() as session:
        original = await session.scalar(
            select(AuthSession).where(AuthSession.identity_id == identity_id)
        )
        second = await session.scalar(
            select(AuthSession).where(AuthSession.identity_id == other_id)
        )
        assert original is not None and original.revoked_at is not None
        assert second is not None and second.revoked_at is None


async def test_cli_current_logout_still_requires_valid_bearer(human_security):
    """无Cookie严格JSON仍以有效人工Bearer退出；过期票据不能成为CLI或其他动作的身份。"""
    from agent_platform.modules.identity.tokens import ConsoleTokens

    database, settings, client, identity_id, _ = human_security
    response = await client.post(
        "/admin/platform/auth/login", json={"username": "person", "password": PASSWORD}
    )
    assert response.status_code == 200
    login = response.json()
    assert "set-cookie" not in response.headers
    codec = ConsoleTokens(settings)
    claims = codec.decode(login["access_token"])
    timestamp = int(datetime.now(UTC).timestamp())
    expired = codec.encode(
        claims.model_copy(
            update={"iat": timestamp - 3600, "nbf": timestamp - 3600, "exp": timestamp - 1}
        )
    )
    rejected = await client.post(
        "/admin/platform/auth/logout", json={}, headers={"Authorization": f"Bearer {expired}"}
    )
    assert rejected.status_code == 401
    rejected_all = await client.post(
        "/admin/platform/auth/logout-all", json={}, headers={"Authorization": f"Bearer {expired}"}
    )
    assert rejected_all.status_code == 401
    async with database.sessions() as session:
        row = await session.scalar(
            select(AuthSession).where(AuthSession.identity_id == identity_id)
        )
        assert row is not None and row.revoked_at is None
    completed = await client.post(
        "/admin/platform/auth/logout", json={}, headers={"Authorization": f"Bearer {login['access_token']}"}
    )
    assert completed.status_code == 204
    async with database.sessions() as session:
        row = await session.scalar(
            select(AuthSession).where(AuthSession.identity_id == identity_id)
        )
        assert row is not None and row.revoked_at is not None


@pytest.mark.parametrize("token_purpose", ["expired_console", "application"])
async def test_cookie_logout_exception_does_not_authorize_other_actions(
    human_security, token_purpose
):
    """Cookie撤销例外不扩展到全部退出或活动，过期人工/应用JWT仍被Actor链拒绝。"""
    from agent_platform.modules.applications.schemas import ApplicationClaims
    from agent_platform.modules.applications.tokens import ApplicationTokens
    from agent_platform.modules.identity.tokens import ConsoleTokens

    database, settings, client, identity_id, _ = human_security
    initial = (await browser_login(client)).json()
    timestamp = int(datetime.now(UTC).timestamp())
    if token_purpose == "expired_console":
        codec = ConsoleTokens(settings)
        claims = codec.decode(initial["access_token"])
        token = codec.encode(
            claims.model_copy(
                update={"iat": timestamp - 3600, "nbf": timestamp - 3600, "exp": timestamp - 1}
            )
        )
    else:
        client_id = new_id()
        token = ApplicationTokens(settings).encode(
            ApplicationClaims(
                sub=client_id,
                client_id=client_id,
                jti=new_id(),
                credential_id=new_id(),
                scope="run:read",
                authz_revision=1,
                iat=timestamp,
                nbf=timestamp,
                exp=timestamp + 300,
            )
        )
    proof = {**headers(initial), "Authorization": f"Bearer {token}"}
    for path in ("/admin/platform/auth/logout-all", "/admin/platform/auth/session/activity"):
        rejected = await client.post(path, json={}, headers=proof)
        assert rejected.status_code == 401
        assert "set-cookie" not in rejected.headers
    async with database.sessions() as session:
        row = await session.scalar(
            select(AuthSession).where(AuthSession.identity_id == identity_id)
        )
        assert row is not None and row.revoked_at is None
