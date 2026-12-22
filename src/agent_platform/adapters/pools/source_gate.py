"""来源请求并发门禁；连接池大小和请求并发是两个独立且有界的约束。"""

import asyncio


class SourceGate:
    """同进程同租户/连接共享，所有修订/凭据/用途共同占用。"""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.active = 0
        self._changed = asyncio.Event()

    def resize(self, limit: int) -> None:
        """下调不取消已执行请求；后续请求等待存量降至新上限。"""
        self.limit = limit
        self._changed.set()

    async def acquire(self) -> None:
        """等待时由调用方的池等待/运行总 deadline 取消；不自行无限重试。"""
        while self.active >= self.limit:
            self._changed.clear()
            await self._changed.wait()
        self.active += 1

    def release(self) -> None:
        """同一事件循环中同步归还，唤醒等待者后仍须重新检查额度。"""
        self.active -= 1
        self._changed.set()
