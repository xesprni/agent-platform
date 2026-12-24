"""由宿主生命周期显式启动的周期/退出导出；不创建全局指标或数据库钩子。"""

import asyncio
import logging
from collections.abc import Callable

from agent_platform.shared.observability.catalog import MetricsLimits
from agent_platform.shared.observability.export import SnapshotEncoder
from agent_platform.shared.observability.registry import ProcessMetrics


class MetricsEmitter:
    """每次只导出一个有界快照；磁盘/日志I/O移出事件循环，失败不泄露正文。"""

    def __init__(
        self,
        metrics: ProcessMetrics,
        *,
        interval_seconds: float,
        sink: Callable[[str], None] | None = None,
    ) -> None:
        if not 0 < interval_seconds <= 300:
            raise ValueError("导出间隔必须大于0且不超过300秒")
        self._metrics = metrics
        self._encoder = SnapshotEncoder(metrics.options)
        self._interval = interval_seconds
        self._sink = sink
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        self._closed = False
        self.failed_exports = 0

    def start(self) -> None:
        """必须在所属进程的事件循环启动；重复启动无副作用，关闭后不可重启。"""
        if self._closed:
            raise RuntimeError("指标导出器已关闭")
        if self._task is not None:
            return
        if self._sink is None:
            logger = logging.getLogger("agent_platform.metrics")
            logger.setLevel(logging.INFO)
            logger.propagate = False
            if not logger.handlers:
                handler = logging.StreamHandler()
                handler.setFormatter(logging.Formatter("%(message)s"))
                logger.addHandler(handler)
            self._sink = logger.info
        self._task = asyncio.create_task(self._run())

    def _emit(self) -> None:
        try:
            if self._sink is not None:
                for line in self._encoder.encode(self._metrics.snapshot()):
                    self._sink(line)
        except Exception:
            # 导出失败只累加有限诊断，不让日志故障改变业务结果或输出异常秘密。
            self._metrics.record_export_failure()
            self.failed_exports = min(self.failed_exports + 1, MetricsLimits.MAX_COUNTER)

    async def _run(self) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self._interval)
            except TimeoutError:
                await asyncio.to_thread(self._emit)

    async def close(self) -> None:
        """停止周期任务并等待当前导出结束，再输出一次最终快照；不重复最终输出。"""
        if self._closed:
            return
        self._closed = True
        self._stop.set()
        if self._task is not None:
            await self._task
            await asyncio.to_thread(self._emit)
            self._task = None
