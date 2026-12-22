"""固定人工账号能力与服务隔离；不使用数据库替身证明事务锁。"""

from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.database import new_id
from agent_platform.modules.identity.access_bootstrap import AccessBootstrapService
from agent_platform.modules.identity.access_models import TenantSecurityPolicy
from agent_platform.modules.identity.access_schemas import CreateAccount, UpdateAccount
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.constants import AuthorizationMode, CredentialState
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import HumanPermissions, Permission
from agent_platform.modules.identity.service import IdentityService
from agent_platform.shared.contracts import DomainError


def identity(
    *, kind: str = "human", is_admin: bool = False, mode: str = AuthorizationMode.SIMPLE
) -> Identity:
    """仅构造持久字段投影，不把未flush默认值当作数据库行为。"""
    return Identity(
        id=1,
        uid=new_id(),
        tenant_id="simple-unit",
        username="synthetic",
        display_name="合成身份",
        kind=kind,
        is_admin=is_admin,
        authz_mode=mode,
        enabled=True,
        password_hash="synthetic-hash",
        credential_state=CredentialState.READY,
        credential_epoch=4,
        revision=2,
        permissions=[Permission.IDENTITY_MANAGE, Permission.ROLES_MANAGE],
    )


@pytest.mark.parametrize(
    "mode",
    [
        AuthorizationMode.SIMPLE,
        AuthorizationMode.LEGACY,
        AuthorizationMode.ROLES,
        "historical_unknown",
    ],
)
@pytest.mark.parametrize("is_admin", [False, True])
async def test_human_fixed_permissions_never_query_or_merge_roles(mode: str, is_admin: bool):
    session = AsyncMock(spec=AsyncSession)
    row = identity(is_admin=is_admin, mode=mode)
    actor = await AuthorizationReader(session).actor(row)
    assert actor.permissions == (HumanPermissions.ADMIN if is_admin else HumanPermissions.STANDARD)
    assert len(actor.permissions) == (15 if is_admin else 7)
    assert actor.is_admin is is_admin and actor.roles == ()
    assert Permission.ROLES_MANAGE not in actor.permissions
    session.scalars.assert_not_awaited()
    session.execute.assert_not_awaited()
    assert actor.model_dump()["is_admin"] is is_admin
    assert "internal_id" not in actor.model_dump()
    assert IdentityService.actor(row) == actor


async def test_service_is_admin_flag_cannot_grant_human_administration():
    session = AsyncMock(spec=AsyncSession)
    row = identity(kind="service", is_admin=True, mode=AuthorizationMode.LEGACY)
    row.permissions = sorted(
        HumanPermissions.ADMIN | {Permission.ROLES_READ, Permission.ROLES_MANAGE}
    )
    actor = await AuthorizationReader(session).actor(row)
    assert not actor.is_admin
    assert not actor.permissions.intersection(HumanPermissions.ADMIN_ONLY)
    assert Permission.REVIEW not in actor.permissions
    assert actor.permissions == HumanPermissions.STANDARD - {Permission.REVIEW}
    session.scalars.assert_not_awaited()


async def test_service_roles_use_only_current_role_permissions_and_keep_human_boundary():
    session = AsyncMock(spec=AsyncSession)
    session.scalars.return_value = [
        Permission.EXECUTE,
        Permission.REVIEW,
        Permission.APPLICATIONS_MANAGE,
    ]
    result = MagicMock()
    result.all.return_value = []
    session.execute.return_value = result
    row = identity(kind="service", is_admin=True, mode=AuthorizationMode.ROLES)
    row.permissions = [Permission.DATA_READ]
    actor = await AuthorizationReader(session).actor(row)
    assert actor.permissions == {Permission.EXECUTE}
    assert not actor.is_admin


async def test_service_cannot_use_human_simple_mode():
    with pytest.raises(DomainError) as error:
        await AuthorizationReader(AsyncMock(spec=AsyncSession)).actor(
            identity(kind="service", is_admin=True)
        )
    assert error.value.code == "INVALID_AUTHORIZATION_MODE"


def test_account_requests_have_boolean_type_and_reject_legacy_roles_or_null():
    command = CreateAccount(
        username="synthetic", display_name="合成账号", operation_id=UUID(new_id())
    )
    assert command.is_admin is False
    with pytest.raises(ValidationError):
        CreateAccount.model_validate({**command.model_dump(), "role_ids": [new_id()]})
    assert UpdateAccount(display_name="合成", expected_revision=1).is_admin is None
    with pytest.raises(ValidationError):
        UpdateAccount(display_name="合成", expected_revision=1, is_admin=None)


async def test_bootstrap_cannot_restore_simple_nonadmin_from_residual_permissions():
    session = AsyncMock(spec=AsyncSession)
    row = identity(is_admin=False)
    await AccessBootstrapService(session).ensure_admin(row)
    assert not row.is_admin and row.credential_epoch == 4 and row.revision == 2
    session.scalar.assert_not_awaited()
    session.add.assert_not_called()


async def test_bootstrap_legacy_qualification_is_explicit_and_idempotent():
    session = AsyncMock(spec=AsyncSession)
    session.get.return_value = TenantSecurityPolicy(tenant_id="simple-unit")
    row = identity(mode=AuthorizationMode.LEGACY)
    row.permissions = [Permission.SECURITY_MANAGE]
    service = AccessBootstrapService(session)
    await service.ensure_admin(row)
    assert row.is_admin and row.authz_mode == AuthorizationMode.SIMPLE
    assert row.credential_epoch == 5 and row.revision == 3
    await service.ensure_admin(row)
    assert row.credential_epoch == 5 and row.revision == 3
    session.add.assert_not_called()


async def test_bootstrap_disabled_roles_cannot_fall_back_to_legacy_admin_json():
    session = AsyncMock(spec=AsyncSession)
    session.scalar.return_value = None
    row = identity(mode=AuthorizationMode.ROLES)
    with pytest.raises(DomainError) as error:
        await AccessBootstrapService(session).ensure_admin(row)
    assert error.value.code == "INVALID_BOOTSTRAP_IDENTITY"
    assert not row.is_admin and row.authz_mode == AuthorizationMode.ROLES
    session.scalar.assert_awaited_once()
    session.add.assert_not_called()
