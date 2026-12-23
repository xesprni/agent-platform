"""锁版 MySQL Saver 的观测适配；委托 SDK 公共方法，不复制其内部 SQL。

继承仅用于保留 SDK 所需的 serializer/version/sync 桥接协议；平台业务不依赖此类。
耗时包含 SDK 锁、序列化、池及数据库等待，不宣称纯数据库执行时间。
"""

from collections.abc import AsyncGenerator, AsyncIterator, Iterator, Sequence
from contextlib import aclosing, contextmanager
from typing import Any

from asyncmy import Connection
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
)
from langgraph.checkpoint.mysql._ainternal import Conn
from langgraph.checkpoint.mysql.asyncmy import AsyncMySaver
from langgraph.checkpoint.serde.base import SerializerProtocol

from agent_platform.shared.observability.agent import CheckpointCallMetrics, call_outcome
from agent_platform.shared.observability.contracts import (
    CheckpointOperation,
    MetricsRecorder,
    Outcome,
)
from agent_platform.shared.observability.registry import NullMetrics


class ObservedAsyncMySaver(AsyncMySaver):
    """与 3.0 SDK 签名一致；Any 只保留 SDK 通道值/metadata 的第三方边界。"""

    def __init__(
        self,
        conn: Conn[Connection],
        serde: SerializerProtocol | None = None,
        *,
        metrics: MetricsRecorder | None = None,
    ) -> None:
        super().__init__(conn, serde=serde)
        # 保留 SDK from_conn_string 构造协议；生产 Worker 工厂仍显式注入 recorder。
        self.metrics = metrics if metrics is not None else NullMetrics()

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        """记录一次读取，包括合法的不存在结果；不读取或记录返回内容。"""
        with observe_call(self.metrics, CheckpointOperation.GET):
            return await super().aget_tuple(config)

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        """仅在 SDK 完成后记 success；中断和数据库错误不会变成成功。"""
        with observe_call(self.metrics, CheckpointOperation.PUT):
            return await super().aput(config, checkpoint, metadata, new_versions)

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        """独立统计 pending writes，保持原 SDK 幂等/恢复语义。"""
        with observe_call(self.metrics, CheckpointOperation.PUT_WRITES):
            await super().aput_writes(config, writes, task_id, task_path)

    async def adelete_thread(self, thread_id: str) -> None:
        """只观测已授权的 SDK 删除调用，不输出 thread key。"""
        with observe_call(self.metrics, CheckpointOperation.DELETE):
            await super().adelete_thread(thread_id)

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        """逐次推进计活动秒并显式关闭 SDK generator；提前关闭记 cancelled。

        未开始消费不会创建观测；已开始但被放弃的 iterator 需由调用者 aclose。
        不在适配器缓存条目，也不改变 SDK 的过滤/数量参数。
        """
        items = super().alist(config, filter=filter, before=before, limit=limit)
        async with aclosing(observe_list(self.metrics, items)) as observed:
            async for item in observed:
                yield item


@contextmanager
def observe_call(metrics: MetricsRecorder, operation: CheckpointOperation) -> Iterator[None]:
    """只记录已知操作及结果，不读取检查点内容。"""
    observation = CheckpointCallMetrics(metrics, operation)
    try:
        with observation.active():
            yield
    except BaseException as error:
        observation.outcome = call_outcome(error)
        raise
    finally:
        observation.emit()


async def observe_list(
    metrics: MetricsRecorder, iterator: AsyncIterator[CheckpointTuple]
) -> AsyncGenerator[CheckpointTuple, None]:
    """按实际消费计时，关闭或取消都归还迭代资源。"""
    observation = CheckpointCallMetrics(metrics, CheckpointOperation.LIST)
    observation.outcome = Outcome.CANCELLED
    # 锁版 SDK 的 alist 是 async generator；显式验证以保证其游标关闭协议。
    if not isinstance(iterator, AsyncGenerator):
        raise TypeError("Checkpoint SDK 列表关闭协议不兼容")
    try:
        while True:
            try:
                with observation.active():
                    item = await anext(iterator)
            except StopAsyncIteration:
                observation.outcome = Outcome.SUCCESS
                return
            yield item
    except BaseException as error:
        observation.outcome = call_outcome(error)
        raise
    finally:
        try:
            with observation.active():
                await iterator.aclose()
        except BaseException as error:
            observation.outcome = call_outcome(error)
            raise
        finally:
            observation.emit()
