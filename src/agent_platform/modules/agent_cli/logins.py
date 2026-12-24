"""事件循环内的短期登录。只保留一次性挑战与授权结果，不跨进程或重启恢复。"""

import asyncio
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Final
from uuid import uuid4

from agent_platform.adapters.agent_cli.device_bridge import DeviceProtocol, device_for
from agent_platform.modules.agent_cli.contracts import (
    CliBinding,
    CliDeployment,
    CliTarget,
    LoginPhase,
    LoginView,
)
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.identity.session_contracts import SessionRevocation
from agent_platform.shared.contracts import DomainError


@dataclass(frozen=True, slots=True)
class LoginOwner:
    """可信会话身份，刷新访问令牌不改变会话归属。"""

    tenant: str
    operator: int
    session: str = field(repr=False)

    @classmethod
    def of(cls, actor: Actor) -> "LoginOwner":
        """服务身份和没有有效会话的主体不可持有登录。"""
        if actor.kind != "human" or not actor.session_id:
            raise DomainError("CLI_SESSION", "请重新登录管理台", 403)
        return cls(actor.tenant_id, actor.internal_id, actor.session_id)


@dataclass(frozen=True, kw_only=True)
class LoginTarget:
    """目标与预计修订在发起时固定，后续只接收登录 ID。"""

    binding: CliBinding
    create: CliTarget | None = None
    asset_id: str | None = None
    revision: int | None = None


@dataclass(kw_only=True)
class Login:
    """只有官方提示可进入等待状态，验证通过才能被消费。"""

    owner: LoginOwner
    target: LoginTarget
    deadline: float
    uid: str = field(default_factory=lambda: uuid4().hex)
    phase: LoginPhase = LoginPhase.STARTING
    authorized: asyncio.Event = field(default_factory=asyncio.Event, repr=False)
    code: str | None = field(default=None, repr=False)
    credential: str = field(default="", repr=False)
    task: asyncio.Task[None] | None = field(default=None, repr=False)

    def challenge(self, code: str) -> None:
        """不允许替换已展示的设备码。"""
        if self.phase != LoginPhase.STARTING or not DeviceProtocol.CODE.fullmatch(code):
            raise ValueError
        self.phase, self.code = LoginPhase.WAITING, code

    def view(self) -> LoginView:
        """公开字段只来自白名单。验证开始即丢弃用户码。"""
        return LoginView(
            login_id=self.uid,
            phase=self.phase,
            remaining_seconds=max(0, math.ceil(self.deadline - asyncio.get_running_loop().time())),
            user_code=self.code,
            verification_url=device_for(self.target.binding.cli).URL if self.code else None,
            guidance=GUIDANCE[self.phase],
        )


GUIDANCE: Final = {
    LoginPhase.STARTING: "正在启动隔离登录环境",
    LoginPhase.WAITING: "请在官方页面输入设备码并完成授权",
    LoginPhase.VERIFYING: "已收到授权，正在验证模型",
    LoginPhase.READY: "验证通过，可以保存",
    LoginPhase.FAILED: "登录或验证未通过，请检查设备码、模型权限和网络后重试",
}


class LoginSessions:
    """按进程和租户分配独立名额。预约、消费均无 await，取消等待容器清理后才释放名额。"""

    def __init__(self, deployment: CliDeployment) -> None:
        self.deployment = deployment
        self.items: dict[str, Login] = {}

    def start(
        self, owner: LoginOwner, target: LoginTarget, execute: Callable[[Login], Awaitable[str]]
    ) -> LoginView:
        """拒绝同一会话的并行挑战和同一连接上的并行续登。"""
        tenants = [s for s in self.items.values() if s.owner.tenant == owner.tenant]
        if (
            len(self.items) >= self.deployment.login_slots
            or len(tenants) >= self.deployment.tenant_login_slots
            or any(
                s.owner == owner or (target.asset_id and target.asset_id == s.target.asset_id)
                for s in tenants
            )
        ):
            raise DomainError("CLI_LOGIN_BUSY", "已有登录正在进行或登录名额已满", 409)
        login = Login(
            owner=owner,
            target=target,
            deadline=asyncio.get_running_loop().time() + self.deployment.login_seconds,
        )
        self.items[login.uid] = login
        login.task = asyncio.create_task(self._run(login, execute))
        return login.view()

    async def _run(self, login: Login, execute: Callable[[Login], Awaitable[str]]) -> None:
        try:
            async with asyncio.timeout_at(login.deadline):
                try:
                    secret = await execute(login)
                    if login.phase != LoginPhase.VERIFYING or not secret:
                        raise ValueError
                    login.credential = secret
                    del secret
                    login.phase = LoginPhase.READY
                except Exception:
                    login.phase = LoginPhase.FAILED
                    login.code = None
                    # 失败不保留授权材料，给前端一次读取失败状态的机会后释放并发名额。
                    await asyncio.sleep(self.deployment.login_failure_seconds)
                    return
                # 就绪结果只能短期在内存中等待原会话提交，过期和进程退出均丢弃。
                await asyncio.Event().wait()
        except TimeoutError:
            pass
        finally:
            login.credential = ""
            login.code = None
            self.items.pop(login.uid, None)

    def require(self, uid: str, owner: LoginOwner) -> Login:
        """未知、越权、已消费、已过期统一不可用。"""
        item = self.items.get(uid)
        if (
            item is None
            or item.owner != owner
            or item.deadline <= asyncio.get_running_loop().time()
            or not item.task
            or item.task.cancelling()
        ):
            raise DomainError("CLI_LOGIN_GONE", "登录已过期、已取消或不可用，请重新发起", 404)
        return item

    async def dispose(self, login: Login) -> None:
        """允许幂等回收，重复取消不打断 Podman 的清理。"""
        task = login.task
        if task:
            if not task.cancelling():
                task.cancel()
            await asyncio.shield(asyncio.gather(task, return_exceptions=True))
        self.items.pop(login.uid, None)

    async def revoke(self, target: SessionRevocation) -> None:
        """精确撤销当前进程中匹配的登录。只遍历受总名额限制的会话，不跨租户或操作者。"""
        matches = [
            item
            for item in self.items.values()
            if item.owner.tenant == target.tenant_id
            and item.owner.operator == target.operator
            and (target.session_id is None or item.owner.session == target.session_id)
        ]
        if matches:
            # 立即使 require 失效，即使登出请求随后断开也要让清理继续执行。
            for item in matches:
                if item.task and not item.task.cancelling():
                    item.task.cancel()
            await asyncio.shield(asyncio.gather(*(self.dispose(item) for item in matches)))

    async def close(self) -> None:
        """关闭进程时等待全部登录回收。"""
        await asyncio.gather(*(self.dispose(item) for item in list(self.items.values())))
