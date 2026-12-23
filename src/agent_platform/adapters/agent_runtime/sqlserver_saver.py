"""SQL Server 异步 LangGraph 检查点。使用 SDK 类型序列化器保存消息与通道，元数据为标准 JSON。"""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator, AsyncIterator, Sequence
from contextlib import aclosing
from hashlib import sha256
from typing import Final

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    get_checkpoint_id,
    get_serializable_checkpoint_metadata,
)
from sqlalchemy import ColumnElement, and_, delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_platform.adapters.agent_runtime.checkpoint_metrics import observe_call, observe_list
from agent_platform.adapters.agent_runtime.sqlserver_models import PendingWrite, SavedCheckpoint
from agent_platform.adapters.agent_runtime.state_json import equal, metadata_json
from agent_platform.bootstrap.sqlserver import LockHints
from agent_platform.shared.observability.contracts import CheckpointOperation, MetricsRecorder
from agent_platform.shared.observability.registry import NullMetrics


def _scope(namespace: str) -> bytes:
    return sha256(namespace.encode()).digest()


def _config(thread: str, namespace: str, checkpoint: str) -> RunnableConfig:
    return {
        "configurable": {
            "thread_id": thread,
            "checkpoint_ns": namespace,
            "checkpoint_id": checkpoint,
        }
    }


class SqlServerSaver(BaseCheckpointSaver[int]):
    """图使用异步入口。短事务内锁住准确主键范围，独立于业务事务与任务租约。"""

    PAGE: Final = 32

    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], *, metrics: MetricsRecorder | None = None
    ) -> None:
        super().__init__()
        self.sessions = sessions
        self.metrics = metrics if metrics is not None else NullMetrics()

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        """完整保存快照及其父指针；同一检查点重送可更新，父快照不会被覆盖。"""
        with observe_call(self.metrics, CheckpointOperation.PUT):
            params = config["configurable"]
            thread, namespace = str(params["thread_id"]), params.get("checkpoint_ns") or ""
            identifier = checkpoint["id"]
            encoding, content = self.serde.dumps_typed(checkpoint)
            attributes = metadata_json(get_serializable_checkpoint_metadata(config, metadata))
            async with self.sessions.begin() as session:
                row = await session.scalar(
                    select(SavedCheckpoint)
                    .where(
                        SavedCheckpoint.thread_id == thread,
                        SavedCheckpoint.namespace_hash == _scope(namespace),
                        SavedCheckpoint.checkpoint_id == identifier,
                    )
                    .with_hint(SavedCheckpoint, LockHints.UPSERT, "mssql")
                )
                if row is None:
                    row = SavedCheckpoint(
                        thread_id=thread,
                        namespace=namespace,
                        namespace_hash=_scope(namespace),
                        checkpoint_id=identifier,
                    )
                    session.add(row)
                if row.namespace != namespace:
                    raise ValueError("检查点命名空间冲突")
                row.parent_id = get_checkpoint_id(config)
                row.encoding, row.content, row.attributes = encoding, content, attributes
            return _config(thread, namespace, identifier)

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, object]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        """普通通道首次写入生效，错误、中断及恢复等负序号允许更新。"""
        with observe_call(self.metrics, CheckpointOperation.PUT_WRITES):
            params = config["configurable"]
            thread, namespace = str(params["thread_id"]), params.get("checkpoint_ns") or ""
            identifier = params["checkpoint_id"]
            encoded = [
                (WRITES_IDX_MAP.get(channel, index), channel, self.serde.dumps_typed(value))
                for index, (channel, value) in enumerate(writes)
            ]
            async with self.sessions.begin() as session:
                rows = await session.scalars(
                    select(PendingWrite)
                    .where(
                        PendingWrite.thread_id == thread,
                        PendingWrite.namespace_hash == _scope(namespace),
                        PendingWrite.checkpoint_id == identifier,
                        PendingWrite.task_id == task_id,
                    )
                    .with_hint(PendingWrite, LockHints.UPSERT, "mssql")
                )
                current = {row.position: row for row in rows}
                for position, channel, serialized in encoded:
                    row = current.get(position)
                    if row is None:
                        row = PendingWrite(
                            thread_id=thread,
                            namespace=namespace,
                            namespace_hash=_scope(namespace),
                            checkpoint_id=identifier,
                            task_id=task_id,
                            position=position,
                        )
                        current[position] = row
                        session.add(row)
                    elif row.namespace != namespace:
                        raise ValueError("检查点写入命名空间冲突")
                    elif position >= 0:
                        continue
                    row.task_path, row.channel = task_path, channel
                    row.encoding, row.content = serialized

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        """未传检查点标识则读取该线程和命名空间的最新快照。"""
        with observe_call(self.metrics, CheckpointOperation.GET):
            params = config.get("configurable", {})
            scoped: RunnableConfig = {
                "configurable": {**params, "checkpoint_ns": params.get("checkpoint_ns") or ""}
            }
            async with aclosing(self._list(scoped, None, None, 1)) as items:
                return await anext(items, None)

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, object] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        """分页时不持有连接，先筛选元数据，只有匹配项才加载通道和未决写入。"""
        async with aclosing(
            observe_list(self.metrics, self._list(config, filter, before, limit))
        ) as observed:
            async for item in observed:
                yield item

    async def _list(
        self,
        config: RunnableConfig | None,
        filters: dict[str, object] | None,
        before: RunnableConfig | None,
        limit: int | None,
    ) -> AsyncGenerator[CheckpointTuple, None]:
        if limit is not None and limit <= 0:
            return
        row = SavedCheckpoint
        stmt = select(row.checkpoint_id, row.thread_id, row.namespace_hash, row.attributes)
        if config is not None:
            params = config.get("configurable", {})
            if params.get("thread_id") in (None, ""):
                return
            stmt = stmt.where(row.thread_id == str(params["thread_id"]))
            if (namespace := params.get("checkpoint_ns")) is not None:
                stmt = stmt.where(
                    row.namespace_hash == _scope(namespace), row.namespace == namespace
                )
            if identifier := get_checkpoint_id(config):
                stmt = stmt.where(row.checkpoint_id == identifier)
        if before and before.get("configurable") and (anchor := get_checkpoint_id(before)):
            stmt = stmt.where(row.checkpoint_id < anchor)
        stmt = stmt.order_by(row.checkpoint_id.desc(), row.thread_id, row.namespace_hash)
        page = stmt
        while limit is None or limit > 0:
            size = self.PAGE if filters or limit is None else min(limit, self.PAGE)
            async with self.sessions() as session:
                records = (await session.execute(page.limit(size))).all()
                if not records:
                    return
                keys = []
                for identifier, thread, digest, raw in records:
                    if filters:
                        attributes = json.loads(raw)
                        if any(
                            k not in attributes or not equal(attributes[k], v)
                            for k, v in filters.items()
                        ):
                            continue
                    keys.append((identifier, thread, digest))
                    if len(keys) == limit:
                        break
                items = await self._load(session, keys) if keys else []
            for item in items:
                yield item
                if limit is not None:
                    limit -= 1
            if len(records) < size:
                return
            last, thread, digest, _ = records[-1]
            page = stmt.where(
                or_(
                    row.checkpoint_id < last,
                    and_(row.checkpoint_id == last, row.thread_id > thread),
                    and_(
                        row.checkpoint_id == last,
                        row.thread_id == thread,
                        row.namespace_hash > digest,
                    ),
                )
            )

    async def _load(
        self, session: AsyncSession, keys: list[tuple[str, str, bytes]]
    ) -> list[CheckpointTuple]:
        """SQL Server 不支持多列 IN，按同一页准确三元组读取，不产生交叉匹配。"""

        def targets(model: type[SavedCheckpoint] | type[PendingWrite]) -> ColumnElement[bool]:
            return or_(
                *(
                    and_(
                        model.thread_id == thread,
                        model.namespace_hash == digest,
                        model.checkpoint_id == identifier,
                    )
                    for identifier, thread, digest in keys
                )
            )

        rows = await session.scalars(
            select(SavedCheckpoint)
            .where(targets(SavedCheckpoint))
            .order_by(
                SavedCheckpoint.checkpoint_id.desc(),
                SavedCheckpoint.thread_id,
                SavedCheckpoint.namespace_hash,
            )
        )
        pending = await session.scalars(
            select(PendingWrite)
            .where(targets(PendingWrite))
            .order_by(PendingWrite.task_path, PendingWrite.task_id, PendingWrite.position)
        )
        groups: dict[tuple[str, str, str], list[PendingWrite]] = {}
        for write in pending:
            groups.setdefault((write.thread_id, write.namespace, write.checkpoint_id), []).append(
                write
            )
        result = []
        for row in rows:
            key = (row.thread_id, row.namespace, row.checkpoint_id)
            result.append(
                CheckpointTuple(
                    config=_config(*key),
                    checkpoint=self.serde.loads_typed((row.encoding, row.content)),
                    metadata=json.loads(row.attributes),
                    parent_config=_config(row.thread_id, row.namespace, row.parent_id)
                    if row.parent_id
                    else None,
                    pending_writes=[
                        (
                            item.task_id,
                            item.channel,
                            self.serde.loads_typed((item.encoding, item.content)),
                        )
                        for item in groups.get(key, ())
                    ],
                )
            )
        return result

    async def adelete_thread(self, thread_id: str) -> None:
        """会话已冻结且无写入者时，原子清理所有命名空间的待恢复写入和快照。"""
        with observe_call(self.metrics, CheckpointOperation.DELETE):
            async with self.sessions.begin() as session:
                for model in (PendingWrite, SavedCheckpoint):
                    await session.execute(delete(model).where(model.thread_id == thread_id))
