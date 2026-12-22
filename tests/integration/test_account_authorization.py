"""隔离MySQL固定账号授权；不以SQLite或Actor依赖覆盖证明事务与认证。"""

import asyncio
import os
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

import httpx
import pytest
from identity_fixtures import enroll_test_account
from pwdlib import PasswordHash
from sqlalchemy import func, select

from agent_platform.api.app import create_app
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, aware, database_now, new_id
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.audit.reader import AuditQuery, AuditReader
from agent_platform.modules.audit.security import (
    SecurityEventCommand,
    SecurityEventQuery,
    SecurityEventReader,
    record_security_event,
)
from agent_platform.modules.identity.access_bootstrap import AccessBootstrapService
from agent_platform.modules.identity.access_models import (
    IdentityRole,
    Role,
    RolePermission,
    TenantSecurityPolicy,
)
from agent_platform.modules.identity.access_schemas import (
    AccountAction,
    CreateAccount,
    UpdateAccount,
)
from agent_platform.modules.identity.access_service import SecurityPolicyService
from agent_platform.modules.identity.account_reader import AccountQuery, AccountReader
from agent_platform.modules.identity.account_service import AccountService
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.challenges import ChallengeService
from agent_platform.modules.identity.constants import (
    AccountAuditAction,
    AuthorizationMode,
    CredentialState,
)
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import (
    Actor,
    HumanPermissions,
    LoginCommand,
    Permission,
)
from agent_platform.modules.identity.service import IdentityService
from agent_platform.modules.identity.session_contracts import (
    ChallengePurpose,
    LoginMetadata,
    MfaRequired,
    SessionGrant,
    VerifyMfaCommand,
)
from agent_platform.modules.identity.session_models import AuthSession, IdentityChallenge
from agent_platform.modules.identity.session_service import SessionService
from agent_platform.modules.identity.theme import DEFAULT_THEME
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration
PASSWORD = "synthetic-account-test-password"


@dataclass(frozen=True)
class AccountsFixture:
    """单个测试拥有随机租户与明确的隔离环境配置。"""

    database: Database
    settings: Settings
    actor: Actor
    tenant_id: str


@pytest.fixture
async def accounts_fixture():
    """缺少显式QA文件时跳过，不回退日常业务库。"""
    env_file = os.environ.get("AGENT_PLATFORM_ACCOUNT_QA_ENV_FILE")
    if not env_file:
        pytest.skip("需要显式AGENT_PLATFORM_ACCOUNT_QA_ENV_FILE隔离MySQL配置")
    tenant_id = f"simple-account-{new_id()}"
    settings = Settings(
        _env_file=env_file, bootstrap_tenant_id=tenant_id, bootstrap_username="administrator"
    )
    database = Database(settings)
    async with database.sessions.begin() as session:
        identity = Identity(
            tenant_id=tenant_id,
            username="administrator",
            display_name="隔离管理员",
            kind="human",
            is_admin=True,
            authz_mode=AuthorizationMode.SIMPLE,
            permissions=[],
            password_hash=PasswordHash.recommended().hash(PASSWORD),
        )
        session.add(identity)
        await session.flush()
        await AccessBootstrapService(session).ensure_admin(identity)
        actor = (await AuthorizationReader(session).actor(identity)).model_copy(
            update={
                "auth_time": aware(await database_now(session)),
                "auth_methods": frozenset({"password"}),
            }
        )
    try:
        yield AccountsFixture(database, settings, actor, tenant_id)
    finally:
        await database.close()


async def ready_member(fixture: AccountsFixture, username: str, *, is_admin: bool = False) -> Actor:
    """夹具直接建立可认证账号；产品开通仍须一次激活流程。"""
    async with fixture.database.sessions.begin() as session:
        row = Identity(
            tenant_id=fixture.tenant_id,
            username=username,
            display_name=username,
            kind="human",
            is_admin=is_admin,
            authz_mode=AuthorizationMode.SIMPLE,
            permissions=[],
            password_hash=PasswordHash.recommended().hash(PASSWORD),
        )
        session.add(row)
        await session.flush()
        return (await AuthorizationReader(session).actor(row)).model_copy(
            update={
                "auth_time": aware(await database_now(session)),
                "auth_methods": frozenset({"password"}),
            }
        )


async def enroll_member(fixture: AccountsFixture, username: str) -> SessionGrant:
    """为本测试新建的成员绑定第二因素，保留真实凭据代数和会话。"""
    return await enroll_test_account(
        fixture.database, fixture.settings,
        LoginCommand(username=username, password=PASSWORD, tenant_id=fixture.tenant_id),
    )


async def test_human_type_is_only_authority_despite_old_json_and_roles(accounts_fixture):
    fixture = accounts_fixture
    member = await ready_member(fixture, "ordinary")
    async with fixture.database.sessions.begin() as session:
        role = Role(tenant_id=fixture.tenant_id, code="historical_admin", name="历史管理员")
        session.add(role)
        await session.flush()
        session.add_all(
            [
                RolePermission(role_id=role.id, permission_code=Permission.IDENTITY_MANAGE),
                IdentityRole(
                    tenant_id=fixture.tenant_id, identity_id=member.internal_id, role_id=role.id
                ),
            ]
        )
        identity = await session.get(Identity, member.internal_id)
        identity.permissions = list(HumanPermissions.ADMIN)
        identity.authz_mode = AuthorizationMode.ROLES
        current = await AuthorizationReader(session).actor(identity)
        assert (
            not current.is_admin
            and current.permissions == HumanPermissions.STANDARD
            and current.roles == ()
        )
        identity.is_admin = True
        role.enabled = False
        current = await AuthorizationReader(session).actor(identity)
        assert current.is_admin and current.permissions == HumanPermissions.ADMIN
        assert (
            await session.scalar(
                select(func.count())
                .select_from(IdentityRole)
                .where(IdentityRole.identity_id == member.internal_id)
            )
            == 1
        )


async def test_create_defaults_to_ordinary_without_password_or_role_writes(accounts_fixture):
    fixture = accounts_fixture
    async with fixture.database.sessions() as session:
        created = await AccountService(session, fixture.settings).create(
            CreateAccount(
                username="invited", display_name="待激活账号", operation_id=UUID(new_id())
            ),
            fixture.actor,
        )
        assert not created.account.is_admin and created.account.roles == []
        assert set(created.account.permissions) == HumanPermissions.STANDARD
        assert (
            created.account.credential_state == CredentialState.INVITED and created.activation_token
        )
        assert created.expires_at.utcoffset() == timedelta(0)
        identity = await session.scalar(select(Identity).where(Identity.uid == created.account.id))
        assert identity.password_hash is None and identity.authz_mode == AuthorizationMode.SIMPLE
        assert not await session.scalar(
            select(IdentityRole.identity_id).where(IdentityRole.identity_id == identity.id)
        )
        administrator = await AccountService(session, fixture.settings).create(
            CreateAccount(
                username="invited-admin",
                display_name="待激活管理员",
                is_admin=True,
                operation_id=UUID(new_id()),
            ),
            fixture.actor,
        )
        assert (
            administrator.account.is_admin
            and set(administrator.account.permissions) == HumanPermissions.ADMIN
        )


async def test_ordinary_cannot_manage_accounts_or_read_security_metadata(accounts_fixture):
    fixture = accounts_fixture
    ordinary = await ready_member(fixture, "ordinary")
    async with fixture.database.sessions() as session:
        with pytest.raises(DomainError) as error:
            await AccountService(session, fixture.settings).create(
                CreateAccount(username="blocked", display_name="拒绝", operation_id=UUID(new_id())),
                ordinary,
            )
        assert error.value.code == "FORBIDDEN"
        await session.rollback()
        with pytest.raises(DomainError):
            await AccountReader(session).page(AccountQuery(), ordinary)
        with pytest.raises(DomainError):
            await SecurityEventReader(session).page(SecurityEventQuery(), ordinary)
        assert not await session.scalar(
            select(Identity.id).where(
                Identity.tenant_id == fixture.tenant_id, Identity.username == "blocked"
            )
        )


async def test_service_admin_flag_and_stale_reauthentication_cannot_manage(accounts_fixture):
    fixture = accounts_fixture
    async with fixture.database.sessions.begin() as session:
        service = Identity(
            tenant_id=fixture.tenant_id,
            username="service",
            kind="service",
            is_admin=True,
            authz_mode=AuthorizationMode.LEGACY,
            permissions=list(HumanPermissions.ADMIN),
        )
        session.add(service)
        await session.flush()
        service_actor = await AuthorizationReader(session).actor(service)
        assert not service_actor.is_admin and not service_actor.permissions.intersection(
            HumanPermissions.ADMIN_ONLY
        )
    for actor in [service_actor, fixture.actor.model_copy(update={"auth_time": None})]:
        async with fixture.database.sessions() as session:
            with pytest.raises(DomainError) as error:
                await AccountService(session, fixture.settings).create(
                    CreateAccount(
                        username="blocked", display_name="拒绝", operation_id=UUID(new_id())
                    ),
                    actor,
                )
            assert error.value.code in {"HUMAN_REQUIRED", "REAUTHENTICATION_REQUIRED"}


async def test_self_type_change_is_rejected_but_same_type_profile_update_keeps_epoch(
    accounts_fixture,
):
    fixture = accounts_fixture
    async with fixture.database.sessions() as session:
        with pytest.raises(DomainError) as error:
            await AccountService(session, fixture.settings).update(
                fixture.actor.id,
                UpdateAccount(display_name="不应提交", expected_revision=1, is_admin=False),
                fixture.actor,
            )
        assert error.value.code == "SELF_AUTHORIZATION_FORBIDDEN"
        await session.rollback()
        result = await AccountService(session, fixture.settings).update(
            fixture.actor.id,
            UpdateAccount(display_name="新显示名", expected_revision=1, is_admin=True),
            fixture.actor,
        )
        assert result.is_admin and result.revision == 2 and result.display_name == "新显示名"
        identity = await session.get(Identity, fixture.actor.internal_id)
        assert identity.credential_epoch == 1


async def test_type_changes_revoke_real_sessions_challenges_and_audit_atomically(accounts_fixture):
    fixture = accounts_fixture
    member = await ready_member(fixture, "ordinary")
    grant = await enroll_member(fixture, "ordinary")
    token = grant.response.access_token
    async with fixture.database.sessions.begin() as session:
        target = await session.get(Identity, member.internal_id)
        original_epoch = target.credential_epoch
        await ChallengeService(session, fixture.settings).issue(
            target, ChallengePurpose.PASSWORD_RESET
        )
    async with fixture.database.sessions() as session:
        changed = await AccountService(session, fixture.settings).update(
            member.id,
            UpdateAccount(display_name="管理员", expected_revision=1, is_admin=True),
            fixture.actor,
        )
        assert changed.is_admin and changed.revision == 2
        target = await session.get(Identity, member.internal_id)
        assert target.credential_epoch == original_epoch + 1
        assert (
            await session.scalar(
                select(AuthSession.revoked_at).where(AuthSession.uid == grant.response.user.session_id)
            )
            is not None
        )
        assert (
            await session.scalar(
                select(IdentityChallenge.consumed_at).where(
                    IdentityChallenge.identity_id == target.id
                )
            )
            is not None
        )
        with pytest.raises(DomainError) as error:
            await IdentityService(session, fixture.settings).authenticate(token)
        assert error.value.status_code == 401
        await session.rollback()
    async with fixture.database.sessions() as session:
        service = SessionService(session, fixture.settings)
        admin_login = await service.login(
            LoginCommand(username="ordinary", password=PASSWORD, tenant_id=fixture.tenant_id)
        )
        assert isinstance(admin_login, MfaRequired) and grant.response.recovery_codes
        verified = await service.verify_mfa(
            VerifyMfaCommand(
                challenge_token=admin_login.challenge_token,
                recovery_code=grant.response.recovery_codes[0],
            ),
            LoginMetadata(),
        )
        assert verified.response.user.mfa_enabled and verified.response.user.mfa_required
        new_token = verified.response.access_token
        authenticated = await IdentityService(session, fixture.settings).authenticate(new_token)
        assert authenticated.is_admin
        changed = await AccountService(session, fixture.settings).update(
            member.id,
            UpdateAccount(display_name="普通账号", expected_revision=2, is_admin=False),
            fixture.actor,
        )
        assert not changed.is_admin and changed.revision == 3
        events = (
            await session.scalars(
                select(AuditRecord)
                .where(
                    AuditRecord.tenant_id == fixture.tenant_id,
                    AuditRecord.action == AccountAuditAction.TYPE_CHANGED,
                )
                .order_by(AuditRecord.id)
            )
        ).all()
        assert [event.payload["is_admin"] for event in events] == [True, False]
        with pytest.raises(DomainError):
            await IdentityService(session, fixture.settings).authenticate(new_token)


async def test_stale_revision_cannot_overwrite_account_type(accounts_fixture):
    fixture = accounts_fixture
    member = await ready_member(fixture, "ordinary")
    async with fixture.database.sessions() as session:
        await AccountService(session, fixture.settings).update(
            member.id, UpdateAccount(display_name="已提交", expected_revision=1), fixture.actor
        )
        with pytest.raises(DomainError) as error:
            await AccountService(session, fixture.settings).update(
                member.id,
                UpdateAccount(display_name="旧草稿", expected_revision=1, is_admin=True),
                fixture.actor,
            )
        assert error.value.code == "REVISION_CONFLICT"
        await session.rollback()
        identity = await session.get(Identity, member.internal_id)
        assert (
            not identity.is_admin
            and identity.credential_epoch == 1
            and identity.display_name == "已提交"
        )


async def test_invited_admin_does_not_count_as_last_authenticatable_administrator(accounts_fixture):
    fixture = accounts_fixture
    async with fixture.database.sessions() as session:
        await AccountService(session, fixture.settings).create(
            CreateAccount(
                username="pending-admin",
                display_name="未激活",
                is_admin=True,
                operation_id=UUID(new_id()),
            ),
            fixture.actor,
        )
        with pytest.raises(DomainError) as error:
            await AccountService(session, fixture.settings).set_enabled(
                fixture.actor.id,
                AccountAction(expected_revision=1, reason="并发保护"),
                fixture.actor,
                enabled=False,
            )
        assert error.value.code == "LAST_ADMIN_REQUIRED"
        await session.rollback()
        root = await session.get(Identity, fixture.actor.internal_id)
        assert root.enabled and root.is_admin and root.credential_epoch == 1 and root.revision == 1


async def test_concurrent_admin_disables_leave_one_valid_administrator(accounts_fixture):
    fixture = accounts_fixture
    second = await ready_member(fixture, "second-admin", is_admin=True)
    barrier = asyncio.Barrier(2)

    async def disable_self(actor: Actor) -> str:
        async with fixture.database.sessions() as session:
            await barrier.wait()
            try:
                await AccountService(session, fixture.settings).set_enabled(
                    actor.id,
                    AccountAction(expected_revision=1, reason="并发停用"),
                    actor,
                    enabled=False,
                )
                return "success"
            except DomainError as error:
                await session.rollback()
                return error.code

    assert sorted(await asyncio.gather(disable_self(fixture.actor), disable_self(second))) == [
        "LAST_ADMIN_REQUIRED",
        "success",
    ]
    async with fixture.database.sessions() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(Identity)
                .where(
                    Identity.tenant_id == fixture.tenant_id,
                    Identity.is_admin.is_(True),
                    Identity.enabled.is_(True),
                )
            )
            == 1
        )


async def test_concurrent_type_change_and_disable_share_current_authority_lock(accounts_fixture):
    fixture = accounts_fixture
    second = await ready_member(fixture, "second-admin", is_admin=True)
    barrier = asyncio.Barrier(2)

    async def change_type() -> str:
        async with fixture.database.sessions() as session:
            await barrier.wait()
            try:
                await AccountService(session, fixture.settings).update(
                    second.id,
                    UpdateAccount(display_name="普通账号", expected_revision=1, is_admin=False),
                    fixture.actor,
                )
                return "success"
            except DomainError as error:
                await session.rollback()
                return error.code

    async def disable_root() -> str:
        async with fixture.database.sessions() as session:
            await barrier.wait()
            try:
                await AccountService(session, fixture.settings).set_enabled(
                    fixture.actor.id,
                    AccountAction(expected_revision=1, reason="并发停用"),
                    second,
                    enabled=False,
                )
                return "success"
            except DomainError as error:
                await session.rollback()
                return error.code

    results = await asyncio.gather(change_type(), disable_root())
    assert results.count("success") == 1 and any(
        value in {"FORBIDDEN", "UNAUTHENTICATED"} for value in results
    )
    async with fixture.database.sessions() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(Identity)
                .where(
                    Identity.tenant_id == fixture.tenant_id,
                    Identity.is_admin.is_(True),
                    Identity.enabled.is_(True),
                )
            )
            == 1
        )


async def test_directory_excludes_service_and_other_tenants_with_identical_filters(
    accounts_fixture,
):
    fixture = accounts_fixture
    await ready_member(fixture, "ordinary")
    async with fixture.database.sessions.begin() as session:
        service = Identity(
            tenant_id=fixture.tenant_id,
            username="service",
            kind="service",
            is_admin=True,
            permissions=[],
        )
        other = Identity(
            tenant_id=f"other-{new_id()}",
            username="other",
            kind="human",
            is_admin=True,
            permissions=[],
        )
        session.add_all([service, other])
        await session.flush()
        service_id, other_id = service.uid, other.uid
    async with fixture.database.sessions() as session:
        for flag in (True, False):
            page = await AccountReader(session).page(AccountQuery(is_admin=flag), fixture.actor)
            assert page.total == 1 and len(page.items) == 1 and page.items[0].is_admin is flag
        assert (await AccountReader(session).page(AccountQuery(), fixture.actor)).total == 2
        for target in (service_id, other_id):
            with pytest.raises(DomainError) as error:
                await AccountReader(session).get(target, fixture.actor)
            assert error.value.status_code == 404


async def test_user_theme_is_private_and_revision_checked_across_sessions(accounts_fixture):
    """两台设备并发修改同一账号，同一租户内的其他账号可以独立保存。"""
    fixture = accounts_fixture
    await ready_member(fixture, "ordinary")
    member_grant = await enroll_member(fixture, "ordinary")
    member_headers = {"Authorization": f"Bearer {member_grant.response.access_token}"}
    admin_grant = await enroll_member(fixture, fixture.actor.username)
    assert admin_grant.response.recovery_codes
    path = "/admin/riskcenter/auth/me/theme"
    defaults = DEFAULT_THEME.model_dump(mode="json")
    initial = {"revision": 0, "preferences": defaults}
    app = create_app(fixture.settings)
    app.state.database = fixture.database
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as client:
        assert (await client.get(path)).status_code == 401
        sessions = []
        for recovery_code in admin_grant.response.recovery_codes[:2]:
            login = await client.post(
                "/admin/riskcenter/auth/login",
                json={"username": "administrator", "password": PASSWORD},
            )
            assert login.status_code == 200 and login.json()["next_step"] == "mfa"
            verified = await client.post(
                "/admin/riskcenter/auth/mfa/verify",
                json={
                    "challenge_token": login.json()["challenge_token"],
                    "recovery_code": recovery_code,
                },
            )
            verified.raise_for_status()
            sessions.append({"Authorization": f"Bearer {verified.json()['access_token']}"})
        assert (await client.get(path, headers=sessions[0])).json() == initial
        requests = [
            client.put(
                path,
                headers=headers,
                json={"expected_revision": 0, "preferences": {**defaults, "palette": palette}},
            )
            for headers, palette in zip(sessions, ("ocean", "blue"), strict=True)
        ]
        writes = await asyncio.gather(*requests)
        assert sorted(response.status_code for response in writes) == [200, 409]
        winner = next(response for response in writes if response.is_success).json()
        assert winner["revision"] == 1
        assert (
            next(response for response in writes if not response.is_success).json()["error"]["code"]
            == "THEME_REVISION_CONFLICT"
        )
        for headers in sessions:
            response = await client.get(path, headers=headers)
            assert response.json() == winner and response.headers["cache-control"] == "no-store"
        assert (await client.get(path, headers=member_headers)).json() == initial
        member_choice = {
            **defaults,
            "mode": "dark",
            "palette": "aurora",
            "font_size": "large",
            "layout": "wide",
            "density": "comfortable",
        }
        command = {"expected_revision": 0, "preferences": member_choice}
        rejected = await client.put(
            path, headers=member_headers, json={**command, "identity_id": fixture.actor.id}
        )
        assert rejected.status_code == 422
        invalid = await client.put(
            path,
            headers=member_headers,
            json={**command, "preferences": {**member_choice, "palette": "unknown"}},
        )
        assert invalid.status_code == 422
        saved = await client.put(path, headers=member_headers, json=command)
        assert saved.json() == {"revision": 1, "preferences": member_choice}
        assert (await client.get(path, headers=sessions[1])).json() == winner


async def test_real_asgi_exposes_fixed_type_and_closes_legacy_role_routes(accounts_fixture):
    fixture = accounts_fixture
    await ready_member(fixture, "ordinary")
    token = (await enroll_member(fixture, "administrator")).response.access_token
    ordinary_token = (await enroll_member(fixture, "ordinary")).response.access_token
    app = create_app(fixture.settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://test"
        ) as client:
            headers = {"Authorization": f"Bearer {token}"}
            me = await client.get("/admin/riskcenter/auth/me", headers=headers)
            assert (
                me.status_code == 200 and me.json()["is_admin"] is True and me.json()["roles"] == []
            )
            page = await client.get("/admin/riskcenter/accounts?is_admin=false", headers=headers)
            assert page.status_code == 200 and page.json()["total"] == 1
            assert page.json()["items"][0]["is_admin"] is False
            assert "internal_id" not in page.json()["items"][0]
            assert (
                await client.get(
                    "/admin/riskcenter/accounts", headers={"Authorization": f"Bearer {ordinary_token}"}
                )
            ).status_code == 403
            assert (await client.get("/admin/riskcenter/accounts")).status_code == 401
            for path in ("/admin/riskcenter/roles", "/admin/riskcenter/permissions"):
                assert (await client.get(path, headers=headers)).status_code == 404
            assert (
                await client.put(
                    f"/admin/riskcenter/accounts/{fixture.actor.id}/roles",
                    json={"role_ids": [], "expected_revision": 1},
                    headers=headers,
                )
            ).status_code == 404
            invalid = await client.post(
                "/admin/riskcenter/accounts",
                json={
                    "username": "old-contract",
                    "display_name": "旧角色输入",
                    "role_ids": [],
                    "operation_id": new_id(),
                },
                headers=headers,
            )
            assert invalid.status_code == 422


async def test_anonymous_security_events_stay_separate_from_business_read(accounts_fixture):
    fixture = accounts_fixture
    ordinary = await ready_member(fixture, "ordinary")
    async with fixture.database.sessions.begin() as session:
        record_security_event(
            session,
            SecurityEventCommand(
                tenant_id=fixture.tenant_id,
                action="security.login.failed",
                resource_id=fixture.tenant_id,
                outcome="failure",
                error_code="INVALID_CREDENTIALS",
            ),
        )
    async with fixture.database.sessions() as session:
        page = await SecurityEventReader(session).page(SecurityEventQuery(), fixture.actor)
        event = next(item for item in page.items if item.action == "security.login.failed")
        assert event.actor_id is None and event.actor_name is None
        assert (await AuditReader(session).page(AuditQuery(), ordinary))["total"] == 0
        with pytest.raises(DomainError):
            await SecurityEventReader(session).page(SecurityEventQuery(), ordinary)


async def test_policy_default_read_has_no_hidden_write(accounts_fixture):
    fixture = accounts_fixture
    tenant = f"absent-{new_id()}"
    async with fixture.database.sessions() as session:
        policy = await SecurityPolicyService(session, fixture.settings).current(tenant)
        assert policy.revision == 0 and policy.access_token_seconds == 3600
        assert policy.refresh_token_seconds == policy.session_absolute_seconds == 172800
        assert (
            policy.mfa_mode == "required"
            and await session.get(TenantSecurityPolicy, tenant) is None
        )


async def test_one_time_secret_operation_is_not_reissued_or_reused_for_another_type(
    accounts_fixture,
):
    fixture = accounts_fixture
    command = CreateAccount(
        username="one-shot", display_name="一次凭证", operation_id=UUID(new_id())
    )
    async with fixture.database.sessions() as session:
        await AccountService(session, fixture.settings).create(command, fixture.actor)
        with pytest.raises(DomainError) as error:
            await AccountService(session, fixture.settings).create(command, fixture.actor)
        assert error.value.code == "OPERATION_ALREADY_COMPLETED"
        await session.rollback()
        with pytest.raises(DomainError) as error:
            await AccountService(session, fixture.settings).create(
                command.model_copy(update={"is_admin": True}), fixture.actor
            )
        assert error.value.code == "IDEMPOTENCY_CONFLICT"
        await session.rollback()
        assert (
            await session.scalar(
                select(func.count())
                .select_from(Identity)
                .where(
                    Identity.tenant_id == fixture.tenant_id, Identity.username == command.username
                )
            )
            == 1
        )


async def test_type_change_failure_rolls_back_flag_epoch_session_and_audit(
    accounts_fixture, monkeypatch
):
    from agent_platform.modules.identity import account_service

    fixture = accounts_fixture
    member = await ready_member(fixture, "ordinary")
    grant = await enroll_member(fixture, "ordinary")
    token = grant.response.access_token
    async with fixture.database.sessions() as session:

        original_epoch = (await session.get(Identity, member.internal_id)).credential_epoch

        def fail_audit(*args):
            raise RuntimeError("synthetic audit failure")

        monkeypatch.setattr(account_service, "record_audit", fail_audit)
        with pytest.raises(RuntimeError, match="synthetic audit failure"):
            await AccountService(session, fixture.settings).update(
                member.id,
                UpdateAccount(display_name="不应提交", expected_revision=1, is_admin=True),
                fixture.actor,
            )
        await session.rollback()
        target = await session.get(Identity, member.internal_id)
        assert not target.is_admin and target.credential_epoch == original_epoch and target.revision == 1
        assert (
            await session.scalar(
                select(AuthSession.revoked_at).where(AuthSession.uid == grant.response.user.session_id)
            )
            is None
        )
        assert (
            await session.scalar(
                select(func.count())
                .select_from(AuditRecord)
                .where(
                    AuditRecord.tenant_id == fixture.tenant_id,
                    AuditRecord.action == AccountAuditAction.TYPE_CHANGED,
                )
            )
            == 0
        )
        assert not (await IdentityService(session, fixture.settings).authenticate(token)).is_admin


async def test_authenticated_request_waiting_for_security_lock_rechecks_session(accounts_fixture):
    fixture = accounts_fixture
    token = (await enroll_member(fixture, "administrator")).response.access_token
    async with fixture.database.sessions() as pending, fixture.database.sessions() as holder:
        actor = await IdentityService(pending, fixture.settings).authenticate(token)
        await holder.scalar(
            select(TenantSecurityPolicy)
            .where(TenantSecurityPolicy.tenant_id == fixture.tenant_id)
            .with_for_update()
        )
        entered = asyncio.Event()

        async def create_after_authentication() -> str:
            entered.set()
            try:
                await AccountService(pending, fixture.settings).create(
                    CreateAccount(
                        username="stale-request",
                        display_name="过期请求",
                        operation_id=UUID(new_id()),
                    ),
                    actor,
                )
                return "success"
            except DomainError as error:
                await pending.rollback()
                return error.code

        task = asyncio.create_task(create_after_authentication())
        await entered.wait()
        identity = await holder.get(Identity, fixture.actor.internal_id)
        identity.credential_epoch += 1
        await holder.commit()
        assert await asyncio.wait_for(task, timeout=5) == "UNAUTHENTICATED"
    async with fixture.database.sessions() as session:
        assert not await session.scalar(
            select(Identity.id).where(
                Identity.tenant_id == fixture.tenant_id, Identity.username == "stale-request"
            )
        )
