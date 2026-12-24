"""人工账户管理HTTP适配；规则、锁和秘密签发都由应用服务负责。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response

from agent_platform.api.dependencies import (
    ActorDep,
    SessionDep,
    SettingsDep,
    login_revocation_handler,
)
from agent_platform.modules.identity.access_schemas import (
    AccountAction,
    AccountCreated,
    AccountMfaRecovery,
    AccountPage,
    AccountReset,
    AccountView,
    CreateAccount,
    ResetAccountPassword,
    UpdateAccount,
)
from agent_platform.modules.identity.account_reader import AccountQuery, AccountReader
from agent_platform.modules.identity.account_service import AccountService

router = APIRouter(prefix="/admin/platform/accounts", tags=["账户"])


@router.get("", response_model=AccountPage)
async def accounts(
    session: SessionDep,
    actor: ActorDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=100000)] = 0,
    search: Annotated[str | None, Query(max_length=120)] = None,
    enabled: bool | None = None,
    is_admin: bool | None = None,
    mfa_enabled: bool | None = None,
) -> AccountPage:
    """读取独立权限保护的账号目录。"""
    return await AccountReader(session).page(
        AccountQuery(
            limit=limit,
            offset=offset,
            search=search,
            enabled=enabled,
            is_admin=is_admin,
            mfa_enabled=mfa_enabled,
        ),
        actor,
    )


@router.get("/{account_id}", response_model=AccountView)
async def account(account_id: str, session: SessionDep, actor: ActorDep) -> AccountView:
    """读取同租户账号详情。"""
    return await AccountReader(session).get(account_id, actor)


def account_service(request: Request, session: SessionDep, settings: SettingsDep) -> AccountService:
    """账号管理与本人登出均使用当前进程的登录回收入口。"""
    return AccountService(session, settings, on_revoke=login_revocation_handler(request))


AccountServiceDep = Annotated[AccountService, Depends(account_service)]


@router.post("", response_model=AccountCreated, status_code=201)
async def create_account(
    command: CreateAccount,
    service: AccountServiceDep,
    actor: ActorDep,
    response: Response,
) -> AccountCreated:
    """开通待激活账号，一次秘密响应禁止缓存。"""
    response.headers["Cache-Control"] = "no-store"
    return await service.create(command, actor)


@router.patch("/{account_id}", response_model=AccountView)
async def update_account(
    account_id: str,
    command: UpdateAccount,
    service: AccountServiceDep,
    actor: ActorDep,
) -> AccountView:
    """以期望修订修改资料与可选账号类型。"""
    return await service.update(account_id, command, actor)


@router.post("/{account_id}/disable", response_model=AccountView)
async def disable_account(
    account_id: str,
    command: AccountAction,
    service: AccountServiceDep,
    actor: ActorDep,
) -> AccountView:
    """停用并使旧认证代数失效。"""
    return await service.set_enabled(account_id, command, actor, enabled=False)


@router.post("/{account_id}/enable", response_model=AccountView)
async def enable_account(
    account_id: str,
    command: AccountAction,
    service: AccountServiceDep,
    actor: ActorDep,
) -> AccountView:
    """启用时不恢复任何旧认证状态。"""
    return await service.set_enabled(account_id, command, actor, enabled=True)


@router.post("/{account_id}/reset-password", response_model=AccountReset)
async def reset_password(
    account_id: str,
    command: ResetAccountPassword,
    service: AccountServiceDep,
    actor: ActorDep,
    response: Response,
) -> AccountReset:
    """管理员仅拿到受限恢复凭证，不能取得目标JWT。"""
    response.headers["Cache-Control"] = "no-store"
    return await service.reset_password(account_id, command, actor)


@router.post("/{account_id}/recover-mfa", response_model=AccountMfaRecovery)
async def recover_mfa(
    account_id: str,
    command: ResetAccountPassword,
    service: AccountServiceDep,
    actor: ActorDep,
    response: Response,
) -> AccountMfaRecovery:
    """仅签发受限凭据；目标需当前密码消费，不向管理员返回目标JWT。"""
    response.headers.update({"Cache-Control": "no-store", "Pragma": "no-cache"})
    return await service.recover_mfa(account_id, command, actor)
