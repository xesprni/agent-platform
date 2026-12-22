"""在同一隔离 MySQL 和签名配置下切换模式，验证本地免 MFA 会话与强制 MFA 的边界。"""

import base64
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from cryptography.hazmat.primitives.twofactor.totp import TOTP
from sqlalchemy import update
from test_account_authorization import (
    PASSWORD,
    AccountsFixture,
    enroll_member,
    ready_member,
)
from test_account_authorization import accounts_fixture as accounts_fixture

from agent_platform.api.app import create_app
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import database_now, new_id
from agent_platform.entrypoints.mcp.auth import PlatformTokenVerifier
from agent_platform.modules.identity.otp import OtpProvider
from agent_platform.modules.identity.schemas import Actor, HumanPermissions
from agent_platform.modules.identity.service import IdentityService
from agent_platform.modules.identity.session_contracts import AuthLimits, AuthMethod
from agent_platform.modules.identity.session_models import AuthSession

pytestmark = pytest.mark.integration
ORIGIN = "http://127.0.0.1:5173"
API = "/admin/riskcenter"


def local_settings(fixture: AccountsFixture, *, local_password: bool) -> Settings:
    """保留租户与签名、指定回环来源，只改变部署的本地密码开关。"""
    return Settings.model_validate(
        fixture.settings.model_dump()
        | {
            "local_dev_skip_mfa": local_password,
            "auth_trusted_origins": [ORIGIN],
            "cors_origins": [ORIGIN],
            "auth_cookie_secure": False,
        }
    )


@asynccontextmanager
async def console(
    fixture: AccountsFixture, *, local_password: bool
) -> AsyncIterator[httpx.AsyncClient]:
    """同库构建实际 HTTP 入口，并保持每个客户端的浏览器 Cookie。"""
    app = create_app(local_settings(fixture, local_password=local_password))
    app.state.database = fixture.database
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=ORIGIN) as client:
        yield client


async def login(
    client: httpx.AsyncClient, username: str, password: str = PASSWORD
) -> httpx.Response:
    """通过实际浏览器登录入口提交密码和当前 CSRF。"""
    csrf = await client.get(f"{API}/auth/csrf")
    csrf.raise_for_status()
    return await client.post(
        f"{API}/auth/login",
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf.json()["csrf_token"]},
        json={"username": username, "password": password},
    )


def session_headers(response: httpx.Response) -> dict[str, str]:
    """从成功登录或刷新响应取得这一代会话的证明。"""
    response.raise_for_status()
    grant = response.json()
    return {
        "Authorization": f"Bearer {grant['access_token']}",
        "Origin": ORIGIN,
        "X-CSRF-Token": grant["csrf_token"],
    }


async def bind_authenticator(
    client: httpx.AsyncClient, headers: dict[str, str]
) -> tuple[httpx.Response, TOTP]:
    """通过真实绑定和确认入口登记合成验证器，返回可用于后续验证的测试设备。"""
    enrollment = await client.post(
        f"{API}/auth/mfa/enroll", headers=headers, json={"password": PASSWORD}
    )
    enrollment.raise_for_status()
    pending = enrollment.json()
    otp = OtpProvider._totp(base64.b32decode(pending["secret"]))
    confirmation = await client.post(
        f"{API}/auth/mfa/confirm",
        headers=headers,
        json={
            "enrollment_id": pending["enrollment_id"],
            "code": otp.generate(int(datetime.now(UTC).timestamp())).decode(),
        },
    )
    confirmation.raise_for_status()
    return confirmation, otp


async def verify_challenge(
    client: httpx.AsyncClient, challenge: httpx.Response, proof: dict[str, str]
) -> httpx.Response:
    """密码阶段只能取得挑战。用原浏览器的 CSRF 提交独立的第二因素证明。"""
    challenge.raise_for_status()
    body = challenge.json()
    assert (
        set(body) == {"next_step", "challenge_token", "expires_at"} and body["next_step"] == "mfa"
    )
    assert "set-cookie" not in challenge.headers
    csrf = await client.get(f"{API}/auth/csrf")
    csrf.raise_for_status()
    return await client.post(
        f"{API}/auth/mfa/verify",
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf.json()["csrf_token"]},
        json={"challenge_token": body["challenge_token"], **proof},
    )


async def session_actor(
    fixture: AccountsFixture, grant: httpx.Response, *, local_password: bool
) -> Actor:
    """按签发实例的策略读取持久会话，可检查受限登录的认证事实。"""
    async with fixture.database.sessions() as session:
        return await IdentityService(
            session, local_settings(fixture, local_password=local_password)
        ).authenticate(grant.json()["access_token"], allow_enrollment=True)


@pytest.mark.parametrize("is_admin", [False, True], ids=["member", "admin"])
async def test_unenrolled_local_password_grants_existing_permissions_only(
    accounts_fixture: AccountsFixture, is_admin: bool
):
    await ready_member(accounts_fixture, "operator", is_admin=is_admin)
    async with (
        console(accounts_fixture, local_password=False) as strict,
        console(accounts_fixture, local_password=True) as local,
    ):
        limited = await login(strict, "operator")
        limited_headers = session_headers(limited)
        assert limited.json()["user"]["mfa_required"] is True
        assert limited.json()["user"]["permissions"] == []
        # 切到本地模式不能将已有绑定会话提升为业务会话。
        assert (await local.get(f"{API}/auth/sessions", headers=limited_headers)).status_code == 403

        assert (await login(local, "operator", "wrong-password")).status_code == 401
        grant = await login(local, "operator")
        proof = session_headers(grant)
        user = grant.json()["user"]
        assert grant.json()["expires_in"] > AuthLimits.CHALLENGE_SECONDS
        assert user["mfa_required"] is False and user["mfa_enabled"] is False
        assert user["is_admin"] is is_admin
        assert set(user["permissions"]) == (
            HumanPermissions.ADMIN if is_admin else HumanPermissions.STANDARD
        )
        assert (await local.get(f"{API}/auth/sessions", headers=proof)).status_code == 200
        assert (await local.get(f"{API}/accounts", headers=proof)).status_code == (
            200 if is_admin else 403
        )

        refreshed = await local.post(f"{API}/auth/refresh", json={}, headers=proof)
        proof = session_headers(refreshed)
        assert refreshed.json()["session_expires_at"] == grant.json()["session_expires_at"]
        me = await local.get(f"{API}/auth/me", headers=proof)
        assert me.status_code == 200
        assert me.json()["mfa_required"] is False and me.json()["mfa_enabled"] is False
        # 关闭本地开关后的实例即使共用数据库和签名，也拒绝此前签发的 access 与 refresh。
        strict.cookies.clear()
        strict.cookies.update(local.cookies)
        assert (await strict.get(f"{API}/auth/me", headers=proof)).status_code == 401
        assert (await strict.post(f"{API}/auth/refresh", json={}, headers=proof)).status_code == 401

        # 在本机确认新验证器也不能把本机会话升级为通用会话。
        bound, _ = await bind_authenticator(local, proof)
        bound_proof = session_headers(bound)
        assert bound.json()["user"]["mfa_enabled"]
        assert not bound.json()["user"]["mfa_required"]
        assert bound.json()["session_expires_at"] == grant.json()["session_expires_at"]
        strict.cookies.clear()
        strict.cookies.update(local.cookies)
        assert (await strict.get(f"{API}/auth/me", headers=bound_proof)).status_code == 401
        assert (
            await strict.post(f"{API}/auth/refresh", json={}, headers=bound_proof)
        ).status_code == 401
        assert (await login(strict, "operator")).json()["next_step"] == "mfa"


async def test_enrolled_local_member_reauthenticates_without_losing_factor(
    accounts_fixture: AccountsFixture,
):
    fixture = accounts_fixture
    member = await ready_member(fixture, "ordinary")
    complete = await enroll_member(fixture, member.username)
    assert complete.response.recovery_codes
    async with (
        console(fixture, local_password=True) as local,
        console(fixture, local_password=False) as strict,
    ):
        grant = await login(local, member.username)
        proof = session_headers(grant)
        user = grant.json()["user"]
        assert user["mfa_required"] is False and user["mfa_enabled"] is True
        assert not user["is_admin"] and set(user["permissions"]) == HumanPermissions.STANDARD
        assert (await local.get(f"{API}/accounts", headers=proof)).status_code == 403
        reauth = await local.post(
            f"{API}/auth/reauthenticate", headers=proof, json={"password": PASSWORD}
        )
        assert reauth.status_code == 200
        methods = set(reauth.json()["auth_methods"])
        assert "local_password" in methods and not methods.intersection({"totp", "recovery_code"})
        refused = await local.post(
            f"{API}/auth/mfa/disable", headers=proof, json={"password": PASSWORD}
        )
        assert refused.status_code == 422
        assert (await local.get(f"{API}/auth/me", headers=proof)).json()["mfa_enabled"] is True
        challenge = await login(strict, member.username)
        assert challenge.json()["next_step"] == "mfa" and "access_token" not in challenge.json()

        verifier = PlatformTokenVerifier(
            fixture.database, local_settings(fixture, local_password=True)
        )
        assert await verifier.verify_token(grant.json()["access_token"]) is None
        assert await verifier.verify_token(complete.response.access_token) is not None

        new_password = "updated-local-password-for-test"
        changed = await local.put(
            f"{API}/auth/password",
            json={"current_password": PASSWORD, "new_password": new_password},
            headers=proof,
        )
        assert changed.status_code == 200
        assert (await local.get(f"{API}/auth/me", headers=proof)).status_code == 401
        signed_in = await login(local, member.username, new_password)
        new_proof = session_headers(signed_in)
        assert signed_in.json()["user"]["mfa_enabled"] is True
        disabled = await local.post(
            f"{API}/auth/mfa/disable",
            headers=new_proof,
            json={"password": new_password, "recovery_code": complete.response.recovery_codes[0]},
        )
        assert disabled.status_code == 200
        assert disabled.json()["user"]["mfa_enabled"] is False
        assert disabled.json()["user"]["mfa_required"] is False


@pytest.mark.parametrize("is_admin", [False, True], ids=["member", "admin"])
@pytest.mark.parametrize("use_recovery", [False, True], ids=["totp", "recovery"])
async def test_bound_accounts_require_fresh_mfa_for_every_nonlocal_login(
    accounts_fixture: AccountsFixture, is_admin: bool, use_recovery: bool
):
    """同一绑定账号在本机可密码登录。默认部署每次新登录必须实际完成第二因素。"""
    fixture = accounts_fixture
    member = await ready_member(fixture, "bound-user", is_admin=is_admin)
    async with console(fixture, local_password=False) as setup:
        limited = await login(setup, member.username)
        bound, otp = await bind_authenticator(setup, session_headers(limited))
        codes = bound.json()["recovery_codes"]
    async with (
        console(fixture, local_password=False) as strict,
        console(fixture, local_password=True) as local,
    ):
        local_grant = await login(local, member.username)
        local_proof = session_headers(local_grant)
        assert local_grant.json()["user"]["mfa_enabled"]
        assert not local_grant.json()["user"]["mfa_required"]
        assert (await strict.get(f"{API}/auth/me", headers=local_proof)).status_code == 401
        challenge = await login(strict, member.username)
        wrong = await verify_challenge(
            strict, challenge, {"recovery_code": "invalid-test-recovery"}
        )
        assert wrong.status_code == 401
        assert (await strict.get(f"{API}/auth/sessions")).status_code == 401
        if use_recovery:
            factor = {"recovery_code": codes[0]}
        else:
            following = int(datetime.now(UTC).timestamp()) + AuthLimits.TOTP_STEP_SECONDS
            factor = {"code": otp.generate(following).decode()}
        verified = await verify_challenge(strict, challenge, factor)
        me = await strict.get(f"{API}/auth/me", headers=session_headers(verified))
        assert me.json()["mfa_required"] and me.json()["mfa_enabled"]
        assert me.json()["is_admin"] is is_admin
        assert set(me.json()["permissions"]) == (
            HumanPermissions.ADMIN if is_admin else HumanPermissions.STANDARD
        )
        assert (await verify_challenge(strict, challenge, factor)).status_code == 401
        again = await login(strict, member.username)
        assert again.json()["next_step"] == "mfa" and "access_token" not in again.json()


@pytest.mark.parametrize("local_password", [False, True], ids=["strict", "local"])
async def test_admin_needs_both_proofs_to_change_own_password(
    accounts_fixture: AccountsFixture, local_password: bool
):
    """验证初次绑定、改密与会话权限。改密成功后旧会话不可复用。"""
    fixture = accounts_fixture
    other = await ready_member(fixture, "other-member")
    password_change = {
        "current_password": PASSWORD,
        "new_password": "updated-admin-password-for-test",
    }
    async with console(fixture, local_password=local_password) as client:
        grant = await login(client, fixture.actor.username)
        proof = session_headers(grant)
        user = grant.json()["user"]
        assert user["is_admin"] is local_password
        assert set(user["permissions"]) == (HumanPermissions.ADMIN if local_password else set())
        assert user["mfa_required"] is (not local_password) and not user["mfa_enabled"]
        assert (grant.json()["expires_in"] > AuthLimits.CHALLENGE_SECONDS) is local_password
        async with fixture.database.sessions.begin() as session:
            stale = await database_now(session) - timedelta(hours=1)
            await session.execute(
                update(AuthSession)
                .where(AuthSession.identity_id == fixture.actor.internal_id)
                .values(auth_time=stale)
            )
        refreshed = await client.post(f"{API}/auth/refresh", json={}, headers=proof)
        proof = session_headers(refreshed)
        before_binding = await session_actor(fixture, refreshed, local_password=local_password)
        assert refreshed.json()["session_expires_at"] == grant.json()["session_expires_at"]
        expected_status = 200 if local_password else 403
        assert (await client.get(f"{API}/accounts", headers=proof)).status_code == expected_status
        unbound_change = await client.put(
            f"{API}/auth/password", headers=proof, json=password_change
        )
        assert (
            unbound_change.status_code == 403
            and unbound_change.json()["error"]["code"] == "MFA_REQUIRED"
        )
        assert (
            await client.post(
                f"{API}/auth/mfa/enroll",
                headers={"Origin": ORIGIN, "Authorization": proof["Authorization"]},
                json={},
            )
        ).status_code == 403
        confirm, otp = await bind_authenticator(client, proof)
        bound = confirm.json()
        recovery_code = bound["recovery_codes"][0]
        after_binding = await session_actor(fixture, confirm, local_password=local_password)
        if local_password:
            assert bound["session_expires_at"] == grant.json()["session_expires_at"]
            # 本机管理员首次绑定仅验证新设备，原会话的认证时间保持不变。
            assert after_binding.auth_time == before_binding.auth_time
            assert after_binding.auth_methods == {AuthMethod.LOCAL_PASSWORD}
        else:
            assert bound["expires_in"] > AuthLimits.CHALLENGE_SECONDS
            assert after_binding.auth_methods == {AuthMethod.PASSWORD, AuthMethod.TOTP}
        assert (await client.get(f"{API}/auth/me", headers=proof)).status_code == 401
        logged = await login(client, fixture.actor.username)
        if not local_password:
            logged = await verify_challenge(
                client, logged, {"recovery_code": bound["recovery_codes"][-1]}
            )
        proof = session_headers(logged)
        me = await client.get(f"{API}/auth/me", headers=proof)
        assert me.json()["mfa_enabled"] and me.json()["mfa_required"] is (not local_password)
        assert (await client.get(f"{API}/accounts", headers=proof)).status_code == 200
        application = await client.post(
            f"{API}/applications",
            headers=proof,
            json={"name": "管理员会话应用", "operation_id": new_id()},
        )
        assert application.status_code == 201
        issue = await client.post(
            f"{API}/applications/{application.json()['id']}/credentials",
            headers=proof,
            json={"name": "测试凭证", "operation_id": new_id()},
        )
        assert issue.status_code == 201
        policy = await client.get(f"{API}/security/policy", headers=proof)
        change = await client.put(
            f"{API}/security/policy",
            headers=proof,
            json={
                "expected_revision": policy.json()["revision"],
                "reason": "验证仍有效的管理员会话",
            },
        )
        assert change.status_code == 200
        reset = {"expected_revision": 1, "reason": "隔离验证", "operation_id": new_id()}
        self_reset = await client.post(
            f"{API}/accounts/{fixture.actor.id}/reset-password", headers=proof, json=reset
        )
        assert (
            self_reset.status_code == 403
            and self_reset.json()["error"]["code"] == "SELF_PASSWORD_RESET_FORBIDDEN"
        )
        other_reset = await client.post(
            f"{API}/accounts/{other.id}/reset-password",
            headers=proof,
            json=reset | {"operation_id": new_id()},
        )
        assert other_reset.status_code == 200 and other_reset.json()["reset_token"]

        wrong_password = await client.put(
            f"{API}/auth/password",
            headers=proof,
            json=password_change
            | {"current_password": "incorrect-password", "recovery_code": recovery_code},
        )
        assert wrong_password.status_code == 401
        invalid_factor = {} if local_password else {"recovery_code": "invalid-recovery-code"}
        refused = await client.put(
            f"{API}/auth/password", headers=proof, json=password_change | invalid_factor
        )
        assert refused.status_code == 401
        if local_password:
            factor = {"recovery_code": recovery_code}
        else:
            # 绑定已消费当前步，另一合法时间步可独立证明本次改密。
            next_step = int(datetime.now(UTC).timestamp()) + AuthLimits.TOTP_STEP_SECONDS
            factor = {"code": otp.generate(next_step).decode()}
        changed = await client.put(
            f"{API}/auth/password",
            headers=proof,
            json=password_change | factor,
        )
        assert changed.status_code == 200
        assert (await client.get(f"{API}/auth/me", headers=proof)).status_code == 401
        new_grant = await login(client, fixture.actor.username, password_change["new_password"])
        new_grant.raise_for_status()


@pytest.mark.parametrize("local_password", [False, True], ids=["strict", "local"])
async def test_admin_requires_original_factor_to_disable_and_rebind(
    accounts_fixture: AccountsFixture, local_password: bool
):
    """验证解绑时的双重证明、旧会话撤销和新旧恢复码的隔离。"""
    fixture = accounts_fixture
    current_password = PASSWORD
    async with console(fixture, local_password=local_password) as client:
        original = await login(client, fixture.actor.username)
        confirmation, otp = await bind_authenticator(client, session_headers(original))
        bound = confirmation.json()
        recovery_code = bound["recovery_codes"][0]
        new_grant = await login(client, fixture.actor.username)
        if not local_password:
            new_grant = await verify_challenge(
                client, new_grant, {"recovery_code": bound["recovery_codes"][-1]}
            )
        new_headers = session_headers(new_grant)
        before_disable = await session_actor(fixture, new_grant, local_password=local_password)
        code = otp.generate(int(datetime.now(UTC).timestamp())).decode()
        disable_url = f"{API}/auth/mfa/disable"
        for invalid in (
            {},
            {"password": current_password},
            {"recovery_code": recovery_code},
            {"password": current_password, "code": code, "recovery_code": recovery_code},
        ):
            refusal = await client.post(disable_url, headers=new_headers, json=invalid)
            assert refusal.status_code == 422
            assert current_password not in refusal.text and recovery_code not in refusal.text
        wrong_factor = {
            "password": current_password,
            "recovery_code": "incorrect-recovery-code",
        }
        assert (
            await client.post(disable_url, headers=new_headers, json=wrong_factor)
        ).status_code == 401
        remaining_code = bound["recovery_codes"][1]
        bad_password = {"password": "incorrect-password", "recovery_code": remaining_code}
        assert (
            await client.post(disable_url, headers=new_headers, json=bad_password)
        ).status_code == 401
        assert (await client.get(f"{API}/auth/me", headers=new_headers)).json()[
            "mfa_enabled"
        ] is True
        # 仍有原绑定时，首次绑定入口不得覆盖原验证器。
        assert (
            await client.post(f"{API}/auth/mfa/enroll", headers=new_headers, json={})
        ).status_code == 409
        if local_password:
            # 绑定已使用当前时间步，选用允许偏移中的下一步，验证不可复用的真实动态码。
            next_step = int(datetime.now(UTC).timestamp()) + AuthLimits.TOTP_STEP_SECONDS
            disable_proof = {"code": otp.generate(next_step).decode()}
        else:
            disable_proof = {"recovery_code": remaining_code}
        disabled = await client.post(
            disable_url, headers=new_headers, json={"password": current_password, **disable_proof}
        )
        disabled.raise_for_status()
        assert disabled.json()["user"]["mfa_enabled"] is False
        assert disabled.json()["user"]["mfa_required"] is (not local_password)
        after_disable = await session_actor(fixture, disabled, local_password=local_password)
        assert after_disable.auth_time > before_disable.auth_time
        if local_password:
            assert disabled.json()["session_expires_at"] == new_grant.json()["session_expires_at"]
            assert after_disable.auth_methods == {AuthMethod.LOCAL_PASSWORD}
        else:
            assert not disabled.json()["user"]["permissions"]
            assert disabled.json()["expires_in"] <= AuthLimits.CHALLENGE_SECONDS
            assert after_disable.auth_methods == {AuthMethod.PASSWORD}
        assert (await client.get(f"{API}/auth/me", headers=new_headers)).status_code == 401
        unbound_headers = session_headers(disabled)
        stale = await client.post(
            disable_url,
            headers=unbound_headers,
            json={"password": current_password, **disable_proof},
        )
        assert (stale.status_code, stale.json()["error"]["code"]) == (
            (409, "MFA_NOT_ENABLED") if local_password else (403, "MFA_REQUIRED")
        )
        rebound, _ = await bind_authenticator(client, unbound_headers)
        assert len(rebound.json()["recovery_codes"]) == AuthLimits.RECOVERY_COUNT
        assert set(rebound.json()["recovery_codes"]).isdisjoint(bound["recovery_codes"])
        old_code = {"password": current_password, "recovery_code": bound["recovery_codes"][-2]}
        refused = await client.post(disable_url, headers=session_headers(rebound), json=old_code)
        assert refused.status_code == 401


@pytest.mark.parametrize(
    ("methods", "local_password", "management_status"),
    [
        ([AuthMethod.ADMIN_PASSWORD], False, 401),
        ([AuthMethod.ADMIN_PASSWORD], True, 401),
        ([AuthMethod.PASSWORD], False, 403),
        ([AuthMethod.LOCAL_PASSWORD], False, 401),
        ([AuthMethod.LOCAL_PASSWORD], True, 201),
        ([AuthMethod.PASSWORD, AuthMethod.TOTP], False, 201),
    ],
    ids=[
        "legacy-admin-strict",
        "legacy-admin-local",
        "enrollment",
        "local-disabled",
        "local-enabled",
        "verified-mfa",
    ],
)
async def test_pre_upgrade_admin_sessions_keep_their_authentication_level(
    accounts_fixture: AccountsFixture,
    methods: list[AuthMethod],
    local_password: bool,
    management_status: int,
):
    """以历史格式保存管理员会话，分别验证现有访问令牌及刷新轮换后的实际管理权限。"""
    fixture = accounts_fixture
    async with console(fixture, local_password=local_password) as client:
        grant = await login(client, fixture.actor.username)
        if AuthMethod.TOTP in methods or AuthMethod.ADMIN_PASSWORD in methods:
            grant, _ = await bind_authenticator(client, session_headers(grant))
        proof = session_headers(grant)
        actor = await session_actor(fixture, grant, local_password=local_password)
        async with fixture.database.sessions.begin() as session:
            stale = await database_now(session) - timedelta(hours=1)
            await session.execute(
                update(AuthSession)
                .where(AuthSession.uid == actor.session_id)
                .values(auth_methods=methods, auth_time=stale)
            )
        old_request = await client.post(
            f"{API}/applications",
            headers=proof,
            json={"name": "升级前会话", "operation_id": new_id()},
        )
        assert old_request.status_code == management_status
        refreshed = await client.post(f"{API}/auth/refresh", headers=proof, json={})
        if management_status == 401:
            assert refreshed.status_code == 401
            return
        rotated = session_headers(refreshed)
        user = refreshed.json()["user"]
        if management_status == 403:
            assert user["mfa_required"] and not user["is_admin"] and not user["permissions"]
            enrollment = await client.post(f"{API}/auth/mfa/enroll", headers=rotated, json={})
            assert enrollment.status_code == 422
        else:
            assert user["is_admin"] and user["mfa_required"] is (not local_password)
        rotated_request = await client.post(
            f"{API}/applications",
            headers=rotated,
            json={"name": "升级前会话轮换", "operation_id": new_id()},
        )
        assert rotated_request.status_code == management_status
