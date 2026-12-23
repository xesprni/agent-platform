"""SQL Server 异步 LangGraph 检查点。使用 SDK 类型序列化器保存消息与通道，元数据为标准 JSON。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Sequence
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
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_platform.adapters.agent_runtime.sqlserver_models import PendingWrite, SavedCheckpoint
from agent_platform.bootstrap.sqlserver import LockHints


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

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        super().__init__()
        self.sessions = sessions

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        """完整保存快照及其父指针；同一检查点重送可更新，父快照不会被覆盖。"""
        params = config["configurable"]
        thread, namespace = str(params["thread_id"]), params.get("checkpoint_ns", "")
        identifier = checkpoint["id"]
        encoding, content = self.serde.dumps_typed(checkpoint)
        attributes = json.dumps(
            get_serializable_checkpoint_metadata(config, metadata), ensure_ascii=False
        )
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
        params = config["configurable"]
        thread, namespace = str(params["thread_id"]), params.get("checkpoint_ns", "")
        identifier = params["checkpoint_id"]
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
            for index, (channel, value) in enumerate(writes):
                position = WRITES_IDX_MAP.get(channel, index)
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
                row.encoding, row.content = self.serde.dumps_typed(value)

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        """未传检查点标识则读取该线程和命名空间的最新快照。"""
        scoped: RunnableConfig = {"configurable": {"checkpoint_ns": "", **config["configurable"]}}
        return await anext(self.alist(scoped, limit=1), None)

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, object] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        """按检查点倒序分批查询，每页一次合并读取待恢复写入，向图返回时不占连接。"""
        stmt = select(SavedCheckpoint)
        if config is not None:
            params = config["configurable"]
            stmt = stmt.where(SavedCheckpoint.thread_id == str(params["thread_id"]))
            if "checkpoint_ns" in params:
                namespace = params["checkpoint_ns"]
                stmt = stmt.where(
                    SavedCheckpoint.namespace_hash == _scope(namespace),
                    SavedCheckpoint.namespace == namespace,
                )
            if identifier := get_checkpoint_id(config):
                stmt = stmt.where(SavedCheckpoint.checkpoint_id == identifier)
        if before is not None and (anchor := get_checkpoint_id(before)):
            stmt = stmt.where(SavedCheckpoint.checkpoint_id < anchor)
        stmt = stmt.order_by(
            SavedCheckpoint.checkpoint_id.desc(),
            SavedCheckpoint.thread_id,
            SavedCheckpoint.namespace_hash,
        )
        offset = 0
        while limit is None or limit > 0:
            size = self.PAGE if limit is None else min(limit, self.PAGE)
            async with self.sessions() as session:
                rows = (await session.scalars(stmt.offset(offset).limit(size))).all()
                if not rows:
                    return
                pending = await session.scalars(
                    select(PendingWrite)
                    .where(
                        PendingWrite.checkpoint_id.in_([row.checkpoint_id for row in rows]),
                        PendingWrite.thread_id.in_([row.thread_id for row in rows]),
                        PendingWrite.namespace_hash.in_([row.namespace_hash for row in rows]),
                    )
                    .order_by(PendingWrite.task_id, PendingWrite.position)
                )
                groups: dict[tuple[str, str, str], list[PendingWrite]] = {}
                for write in pending:
                    groups.setdefault(
                        (write.thread_id, write.namespace, write.checkpoint_id), []
                    ).append(write)
            for row in rows:
                attributes = json.loads(row.attributes)
                if filter and any(attributes.get(key) != value for key, value in filter.items()):
                    continue
                key = (row.thread_id, row.namespace, row.checkpoint_id)
                yield CheckpointTuple(
                    config=_config(*key),
                    checkpoint=self.serde.loads_typed((row.encoding, row.content)),
                    metadata=attributes,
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
                if limit is not None:
                    limit -= 1
            offset += len(rows)
            if len(rows) < size:
                return

    async def adelete_thread(self, thread_id: str) -> None:
        """会话已冻结且无写入者时，原子清理所有命名空间的待恢复写入和快照。"""
        async with self.sessions.begin() as session:
            for model in (PendingWrite, SavedCheckpoint):
                await session.execute(delete(model).where(model.thread_id == thread_id))
