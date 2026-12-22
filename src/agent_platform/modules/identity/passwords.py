"""受控Argon2计算：进程内并发有界，等待和取消不会释放仍在计算的名额。"""

import asyncio
from functools import lru_cache
from typing import Final

from pwdlib import PasswordHash
from pwdlib.exceptions import UnknownHashError

from agent_platform.bootstrap.config import Settings
from agent_platform.shared.contracts import DomainError


@lru_cache(maxsize=1)
def password_hash() -> PasswordHash:
    """同进程复用算法配置。"""
    return PasswordHash.recommended()


# 非账号固定假摘要只用于等价验证成本，不含任何有效账号凭据。
_DUMMY_HASH: Final = "$argon2id$v=19$m=65536,t=3,p=4$K5Hcuf1wgc/OyrVJF+9uHQ$4uUFj2TZ6u7Wy0rFqmHamEOPXmEr9xykk3lh3Jh6Goc"


@lru_cache(maxsize=16)
def hash_budget(loop: asyncio.AbstractEventLoop, concurrency: int) -> asyncio.Semaphore:
    """按事件循环隔离，不跨循环共享异步原语；缓存有界。"""
    return asyncio.Semaphore(concurrency)


class PasswordAuthenticator:
    """数据库连接必须由调用方在进入昂贵计算前释放。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def _compute(self, value: str, encoded: str | None = None) -> str | bool:
        budget = hash_budget(asyncio.get_running_loop(), self.settings.auth_hash_concurrency)
        try:
            await asyncio.wait_for(budget.acquire(), self.settings.auth_hash_wait_seconds)
        except TimeoutError:
            raise DomainError("AUTH_BUSY", "认证服务繁忙，请稍后再试", 429) from None

        def compute() -> str | bool:
            if encoded is None:
                return password_hash().hash(value)
            try:
                return password_hash().verify(value, encoded)
            except (UnknownHashError, ValueError):
                return False

        task = asyncio.create_task(asyncio.to_thread(compute))
        task.add_done_callback(lambda _: budget.release())
        return await asyncio.shield(task)

    async def verify(self, value: str, encoded: str | None) -> bool:
        """未知账号执行固定假摘要；返回布尔值，不回显密码或摘要。"""
        if encoded is None:
            encoded = _DUMMY_HASH
        result = await self._compute(value, encoded)
        return result is True

    async def hash(self, value: str) -> str:
        """新密码按部署策略下限校验，绝不截断。"""
        if not self.settings.password_min_length <= len(value) <= 256:
            raise DomainError("PASSWORD_POLICY", "新密码长度不符合安全策略", 422)
        result = await self._compute(value)
        if not isinstance(result, str):
            raise RuntimeError("密码散列未返回摘要")
        return result
