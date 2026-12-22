"""真实隔离MySQL/ASGI验证受限MFA恢复，不替换可信身份依赖。"""

import asyncio
import base64
import json
import os
import stat
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from identity_fixtures import enroll_test_account
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.api.app import create_app
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.entrypoints.mfa_recovery import RecoveryEnvironment
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.identity.access_bootstrap import AccessBootstrapService
from agent_platform.modules.identity.access_schemas import DeploymentMfaRecoveryCommand
from agent_platform.modules.identity.account_service import AccountService
from agent_platform.modules.identity.constants import AuthorizationMode
from agent_platform.modules.identity.models import ApiKey, Identity
from agent_platform.modules.identity.otp import OtpProvider
from agent_platform.modules.identity.passwords import PasswordAuthenticator
from agent_platform.modules.identity.schemas import LoginCommand, Permission
from agent_platform.modules.identity.session_contracts import (
    AuthLimits,
    AuthMethod,
    ChallengePurpose,
    LoginMetadata,
    MfaRequired,
    SessionGrant,
    VerifyMfaCommand,
)
from agent_platform.modules.identity.session_models import (
    AuthSession,
    FactorRecoveryCode,
    IdentityChallenge,
    MfaFactor,
)
from agent_platform.modules.identity.session_service import SessionService
from agent_platform.modules.identity.tokens import opaque_digest
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration
PASSWORD = "isolated-mfa-recovery-password-42"


@dataclass(frozen=True)
class RecoveryFixture:
    """每例只创建自己的随机租户，所有Bearer都由真实会话服务签发。"""

    database: Database
    settings: Settings
    client: AsyncClient
    administrator_id: str
    administrator_internal_id: int
    admin_headers: dict[str, str] = field(repr=False)
    target_id: str
    target_internal_id: int
    original: SessionGrant = field(repr=False)


@pytest.fixture
async def recovery_qa():
    """缺少显式QA环境时跳过，不回退日常.env。"""
    env_file = os.environ.get("AGENT_PLATFORM_ACCOUNT_QA_ENV_FILE")
    if not env_file:
        pytest.skip("需要显式AGENT_PLATFORM_ACCOUNT_QA_ENV_FILE隔离MySQL配置")
    settings = Settings(_env_file=env_file, bootstrap_tenant_id=f"recovery-{new_id()}")
    database = Database(settings)
    digest = await PasswordAuthenticator(settings).hash(PASSWORD)
    encrypted, secret, _ = OtpProvider(settings).enroll("target")
    async with database.sessions.begin() as session:
        administrator = Identity(
            tenant_id=settings.bootstrap_tenant_id,
            username="administrator",
            authz_mode=AuthorizationMode.SIMPLE,
            is_admin=True,
            permissions=[],
            password_hash=digest,
        )
        session.add(administrator)
        await session.flush()
        await AccessBootstrapService(session).ensure_admin(administrator)
        target = Identity(
            tenant_id=settings.bootstrap_tenant_id,
            username="target",
            password_hash=digest,
            permissions=[],
            authz_mode=AuthorizationMode.SIMPLE,
            is_admin=False,
        )
        session.add(target)
        await session.flush()
        factor = MfaFactor(
            tenant_id=settings.bootstrap_tenant_id,
            identity_id=target.id,
            encrypted_secret=encrypted,
        )
        session.add(factor)
        await session.flush()
        session.add_all(
            FactorRecoveryCode(factor_id=factor.id, code_hash=opaque_digest(new_id()))
            for _ in range(2)
        )
        admin_id, admin_internal, target_id, target_internal = (
            administrator.uid,
            administrator.id,
            target.uid,
            target.id,
        )
    admin_grant = await enroll_test_account(
        database, settings,
        LoginCommand(username="administrator", password=PASSWORD, tenant_id=settings.bootstrap_tenant_id),
    )
    async with database.sessions() as session:
        challenge = await SessionService(session, settings).login(
            LoginCommand(
                username="target", password=PASSWORD, tenant_id=settings.bootstrap_tenant_id
            )
        )
        assert isinstance(admin_grant, SessionGrant) and isinstance(challenge, MfaRequired)
        code = (
            OtpProvider(settings)
            ._totp(base64.b32decode(secret))
            .generate(int(datetime.now(UTC).timestamp()))
            .decode()
        )
        original = await SessionService(session, settings).verify_mfa(
            VerifyMfaCommand(challenge_token=challenge.challenge_token, code=code), LoginMetadata()
        )
    app = create_app(settings)
    app.state.database = database
    try:
        async with AsyncClient(
            transport=ASGITransport(app), base_url="https://recovery.example"
        ) as client:
            yield RecoveryFixture(
                database,
                settings,
                client,
                admin_id,
                admin_internal,
                {"Authorization": f"Bearer {admin_grant.response.access_token}"},
                target_id,
                target_internal,
                original,
            )
    finally:
        await database.close()


async def issue_recovery(qa: RecoveryFixture) -> str:
    """实际管理HTTP签发一次凭据，秘密不进入断言错误输出。"""
    current = await qa.client.get(f"/admin/riskcenter/accounts/{qa.target_id}", headers=qa.admin_headers)
    response = await qa.client.post(
        f"/admin/riskcenter/accounts/{qa.target_id}/recover-mfa",
        headers=qa.admin_headers,
        json={
            "expected_revision": current.json()["revision"],
            "reason": "合成因子遗失",
            "operation_id": new_id(),
        },
    )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert set(response.json()) == {"recovery_token", "expires_at"}
    assert "set-cookie" not in response.headers
    return response.json()["recovery_token"]


async def test_recovery_requires_password_and_never_returns_target_session(recovery_qa):
    """签发不提前关闭因子；当前密码和专用凭据成功后才关闭并撤销旧认证。"""
    qa = recovery_qa
    token = await issue_recovery(qa)
    old = {"Authorization": f"Bearer {qa.original.response.access_token}"}
    assert (await qa.client.get("/admin/riskcenter/auth/me", headers=old)).status_code == 401
    async with qa.database.sessions() as session:
        factor = await session.scalar(
            select(MfaFactor).where(MfaFactor.identity_id == qa.target_internal_id)
        )
        assert factor.enabled
        assert (
            await session.scalar(
                select(func.count())
                .select_from(FactorRecoveryCode)
                .where(FactorRecoveryCode.factor_id == factor.id)
            )
            == 2
        )
        with pytest.raises(DomainError):
            await SessionService(session, qa.settings).refresh(qa.original.refresh_token)
    wrong = await qa.client.post(
        "/admin/riskcenter/auth/mfa/recover", json={"token": token, "password": "incorrect-password"}
    )
    assert wrong.status_code == 401
    async with qa.database.sessions() as session:
        challenge = await session.scalar(
            select(IdentityChallenge).where(IdentityChallenge.token_hash == opaque_digest(token))
        )
        assert challenge.consumed_at is None and challenge.remaining_attempts == AuthLimits.MAX_ATTEMPTS - 1
    crossed = await qa.client.post(
        "/admin/riskcenter/auth/reset-password", json={"token": token, "new_password": PASSWORD}
    )
    assert crossed.status_code == 401
    response = await qa.client.post(
        "/admin/riskcenter/auth/mfa/recover", json={"token": token, "password": PASSWORD}
    )
    assert response.status_code == 200 and response.json() == {"completed": True}
    assert "set-cookie" not in response.headers and response.headers["cache-control"] == "no-store"
    assert (
        await qa.client.post("/admin/riskcenter/auth/mfa/recover", json={"token": token, "password": PASSWORD})
    ).status_code == 401
    async with qa.database.sessions() as session:
        factor = await session.scalar(
            select(MfaFactor).where(MfaFactor.identity_id == qa.target_internal_id)
        )
        assert not factor.enabled
        assert (
            await session.scalar(
                select(func.count())
                .select_from(FactorRecoveryCode)
                .where(FactorRecoveryCode.factor_id == factor.id)
            )
            == 0
        )
        event = await session.scalar(
            select(AuditRecord).where(
                AuditRecord.tenant_id == qa.settings.bootstrap_tenant_id,
                AuditRecord.action == "auth.mfa.recovered",
            )
        )
        assert event.actor_id == qa.target_internal_id and token not in json.dumps(event.payload)
        with pytest.raises(DomainError):
            await SessionService(session, qa.settings).refresh(qa.original.refresh_token)
    login = await qa.client.post(
        "/admin/riskcenter/auth/login", json={"username": "target", "password": PASSWORD}
    )
    assert login.status_code == 200 and "access_token" in login.json()


async def test_recovery_rejects_expiry_other_deployment_service_and_self(recovery_qa):
    """用途/到期/部署租户及人工管理边界均从服务端校验。"""
    qa = recovery_qa
    token = await issue_recovery(qa)
    other_app = create_app(
        qa.settings.model_copy(update={"bootstrap_tenant_id": f"other-{new_id()}"})
    )
    other_app.state.database = qa.database
    async with AsyncClient(
        transport=ASGITransport(other_app), base_url="https://other.example"
    ) as client:
        assert (
            await client.post("/admin/riskcenter/auth/mfa/recover", json={"token": token, "password": PASSWORD})
        ).status_code == 401
    async with qa.database.sessions.begin() as session:
        challenge = await session.scalar(
            select(IdentityChallenge).where(IdentityChallenge.token_hash == opaque_digest(token))
        )
        assert challenge.purpose == ChallengePurpose.MFA_RECOVERY
        challenge.expires_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1)
        machine = Identity(
            tenant_id=qa.settings.bootstrap_tenant_id,
            username="machine",
            kind="service",
            permissions=[str(value) for value in Permission],
        )
        session.add(machine)
        await session.flush()
        key = "agp_" + new_id()
        session.add(ApiKey(identity_id=machine.id, token_hash=opaque_digest(key)))
    assert (
        await qa.client.post("/admin/riskcenter/auth/mfa/recover", json={"token": token, "password": PASSWORD})
    ).status_code == 401
    command = {"expected_revision": 2, "reason": "拒绝测试", "operation_id": new_id()}
    assert (
        await qa.client.post(
            f"/admin/riskcenter/accounts/{qa.target_id}/recover-mfa",
            headers={"Authorization": f"Bearer {key}"},
            json=command,
        )
    ).status_code == 403
    assert (
        await qa.client.post(
            f"/admin/riskcenter/accounts/{qa.administrator_id}/recover-mfa",
            headers=qa.admin_headers,
            json=command,
        )
    ).status_code == 403


async def test_recovery_attempt_limit_locks_account(recovery_qa):
    """达到账号失败上限后，即使提供正确密码也不能消费恢复挑战。"""
    qa = recovery_qa
    token = await issue_recovery(qa)
    for _ in range(AuthLimits.FAILURE_LIMIT):
        response = await qa.client.post(
            "/admin/riskcenter/auth/mfa/recover", json={"token": token, "password": "incorrect-password"}
        )
        assert response.status_code == 401
    response = await qa.client.post(
        "/admin/riskcenter/auth/mfa/recover", json={"token": token, "password": PASSWORD}
    )
    assert response.status_code == 401
    async with qa.database.sessions() as session:
        target = await session.get(Identity, qa.target_internal_id)
        assert target.auth_failure_count == AuthLimits.FAILURE_LIMIT and target.locked_until


async def test_password_reset_keeps_mfa(recovery_qa):
    """正常密码重置仅更新密码，后续登录仍必须验证已启用的因子。"""
    qa = recovery_qa
    current = await qa.client.get(f"/admin/riskcenter/accounts/{qa.target_id}", headers=qa.admin_headers)
    reset = await qa.client.post(
        f"/admin/riskcenter/accounts/{qa.target_id}/reset-password",
        headers=qa.admin_headers,
        json={
            "expected_revision": current.json()["revision"],
            "reason": "合成密码恢复",
            "operation_id": new_id(),
        },
    )
    assert reset.status_code == 200
    assert datetime.fromisoformat(reset.json()["expires_at"]).utcoffset() == timedelta(0)
    reset_token = reset.json()["reset_token"]
    assert (
        await qa.client.post(
            "/admin/riskcenter/auth/mfa/recover", json={"token": reset_token, "password": PASSWORD}
        )
    ).status_code == 401
    completed = await qa.client.post(
        "/admin/riskcenter/auth/reset-password", json={"token": reset_token, "new_password": PASSWORD}
    )
    assert completed.status_code == 200
    login = await qa.client.post(
        "/admin/riskcenter/auth/login", json={"username": "target", "password": PASSWORD}
    )
    assert login.status_code == 200 and login.json()["next_step"] == "mfa"
    assert "access_token" not in login.json()


async def test_recovery_concurrent_consumption_and_commit_ack_loss(recovery_qa, monkeypatch):
    """同代只消费一次；提交确认丢失不回滚已生效的恢复，也不再次签发秘密。"""
    qa = recovery_qa
    token = await issue_recovery(qa)
    original_commit = AsyncSession.commit
    lost = False

    async def commit_then_lose_ack(session):
        nonlocal lost
        recovery = any(
            isinstance(row, AuditRecord) and row.action == "auth.mfa.recovered"
            for row in session.new
        )
        await original_commit(session)
        if recovery and not lost:
            lost = True
            raise OperationalError("commit", {}, RuntimeError("synthetic-ack-loss"))

    monkeypatch.setattr(AsyncSession, "commit", commit_then_lose_ack)
    replies = await asyncio.gather(
        *[
            qa.client.post("/admin/riskcenter/auth/mfa/recover", json={"token": token, "password": PASSWORD})
            for _ in range(2)
        ]
    )
    assert sorted(reply.status_code for reply in replies) == [401, 503]
    assert (
        next(reply for reply in replies if reply.status_code == 503).json()["error"]["code"]
        == "AUTH_RESULT_UNKNOWN"
    )
    async with qa.database.sessions() as session:
        factor = await session.scalar(
            select(MfaFactor).where(MfaFactor.identity_id == qa.target_internal_id)
        )
        assert not factor.enabled
        assert (
            await session.scalar(
                select(func.count())
                .select_from(AuditRecord)
                .where(
                    AuditRecord.tenant_id == qa.settings.bootstrap_tenant_id,
                    AuditRecord.action == "auth.mfa.recovered",
                )
            )
            == 1
        )


async def test_deployment_cli_writes_one_private_file_and_no_session(recovery_qa, tmp_path):
    """只对本例合成管理员执行CLI；stdout无秘密，既有文件拒绝覆盖。"""
    qa = recovery_qa
    output = tmp_path / "recovery.json"
    args = [
        sys.executable,
        "-m",
        "agent_platform.entrypoints.mfa_recovery",
        "--account-id",
        qa.administrator_id,
        "--expected-revision",
        "1",
        "--reason",
        "隔离部署演练",
        "--operation-id",
        new_id(),
        "--output",
        str(output),
    ]
    environment = {
        **os.environ,
        "AGENT_PLATFORM_BOOTSTRAP_TENANT_ID": qa.settings.bootstrap_tenant_id,
        RecoveryEnvironment.PASSWORD: PASSWORD,
    }

    async def run_cli():
        process = await asyncio.create_subprocess_exec(
            *args, env=environment, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        stdout, stderr = await process.communicate()
        return process.returncode, stdout.decode(), stderr.decode()

    code, stdout, stderr = await run_cli()
    assert code == 0 and not stderr and "已写入新建受控文件" in stdout
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    saved = output.read_bytes()
    payload = json.loads(saved)
    assert set(payload) == {"recovery_token", "expires_at"}
    assert payload["recovery_token"] not in stdout and PASSWORD not in stdout
    code, _, _ = await run_cli()
    assert code != 0 and output.read_bytes() == saved
    async with qa.database.sessions() as session:
        factor = await session.scalar(
            select(MfaFactor).where(MfaFactor.identity_id == qa.administrator_internal_id)
        )
        assert factor.enabled
        event = await session.scalar(
            select(AuditRecord).where(
                AuditRecord.tenant_id == qa.settings.bootstrap_tenant_id,
                AuditRecord.action == "security.account.mfa_recovery_issued",
            )
        )
        assert event.payload["source"] == "deployment"
    completed = await qa.client.post(
        "/admin/riskcenter/auth/mfa/recover", json={"token": payload["recovery_token"], "password": PASSWORD}
    )
    assert completed.status_code == 200 and completed.json() == {"completed": True}


async def test_deployment_service_rejects_scope_password_and_revision(recovery_qa):
    """受控部署也不能为未知、其他部署或非管理员主体签发恢复能力。"""
    qa = recovery_qa
    cases = [
        (qa.administrator_id, "wrong-password", 1, qa.settings),
        (qa.target_id, PASSWORD, 1, qa.settings),
        (new_id(), PASSWORD, 1, qa.settings),
        (qa.administrator_id, PASSWORD, 99, qa.settings),
        (
            qa.administrator_id,
            PASSWORD,
            1,
            qa.settings.model_copy(update={"bootstrap_tenant_id": f"other-{new_id()}"}),
        ),
    ]
    for account_id, password, revision, settings in cases:
        async with qa.database.sessions() as session:
            with pytest.raises(DomainError):
                await AccountService(session, settings).recover_mfa_from_deployment(
                    DeploymentMfaRecoveryCommand(
                        account_id=UUID(account_id),
                        password=password,
                        expected_revision=revision,
                        reason="隔离拒绝演练",
                        operation_id=UUID(new_id()),
                    )
                )


@pytest.mark.parametrize(
    ("legacy_password_session", "status"),
    [(True, 401), (False, 403)],
    ids=["admin-password", "verified-mfa"],
)
async def test_recovery_rechecks_canonical_admin_instead_of_residual_permissions(
    recovery_qa, legacy_password_session: bool, status: int
):
    """残留旧管理JSON不能让已降级账号通过HTTP或部署入口签发恢复凭据。"""
    qa = recovery_qa
    async with qa.database.sessions.begin() as session:
        identity = await session.get(Identity, qa.administrator_internal_id)
        assert identity is not None
        identity.is_admin = False
        identity.permissions = [str(value) for value in Permission]
        identity.authz_mode = AuthorizationMode.LEGACY
        if legacy_password_session:
            # 模拟升级前只记录管理员密码的会话。真实双因素会话仍按降级后的账号权限复核。
            old_session = await session.scalar(
                select(AuthSession).where(
                    AuthSession.identity_id == identity.id, AuthSession.revoked_at.is_(None)
                )
            )
            assert old_session is not None
            old_session.auth_methods = [AuthMethod.ADMIN_PASSWORD]
    response = await qa.client.post(
        f"/admin/riskcenter/accounts/{qa.target_id}/recover-mfa",
        headers=qa.admin_headers,
        json={
            "expected_revision": 1,
            "reason": "合成旧权限拒绝",
            "operation_id": new_id(),
        },
    )
    assert response.status_code == status
    async with qa.database.sessions() as session:
        with pytest.raises(DomainError) as error:
            await AccountService(session, qa.settings).recover_mfa_from_deployment(
                DeploymentMfaRecoveryCommand(
                    account_id=UUID(qa.administrator_id),
                    password=PASSWORD,
                    expected_revision=1,
                    reason="合成旧权限拒绝",
                    operation_id=UUID(new_id()),
                )
            )
        assert error.value.code == "FORBIDDEN"
        assert not await session.scalar(
            select(IdentityChallenge.id).where(
                IdentityChallenge.tenant_id == qa.settings.bootstrap_tenant_id,
                IdentityChallenge.purpose == ChallengePurpose.MFA_RECOVERY,
            )
        )
