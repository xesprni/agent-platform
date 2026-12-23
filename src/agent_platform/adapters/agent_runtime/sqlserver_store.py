"""LangGraph 长期记忆端口。命名空间使用 JSON 数组编码，保持段边界、大小写和 Unicode。"""

import asyncio
import json
from collections.abc import Iterable
from datetime import UTC
from hashlib import sha256
from typing import Final

from langgraph.store.base import (
    BaseStore,
    GetOp,
    Item,
    ListNamespacesOp,
    Op,
    PutOp,
    Result,
    SearchItem,
    SearchOp,
)
from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_platform.adapters.agent_runtime.sqlserver_models import MemoryItem
from agent_platform.adapters.agent_runtime.state_json import compare
from agent_platform.bootstrap.database import database_now
from agent_platform.bootstrap.sqlserver import LockHints


def _encode(parts: tuple[str, ...]) -> str:
    return json.dumps(parts, ensure_ascii=False, separators=(",", ":"))


def _match(namespace: tuple[str, ...], op: ListNamespacesOp) -> bool:
    for condition in op.match_conditions or ():
        path = condition.path
        if not path:
            continue
        part = (
            namespace[: len(path)] if condition.match_type == "prefix" else namespace[-len(path) :]
        )
        if len(part) != len(path) or any(
            a != "*" and a != b for a, b in zip(path, part, strict=True)
        ):
            return False
    return True


class SqlServerStore(BaseStore):
    """异步批次在单独事务中完成。项目过期策略由 AgentMemoryCleaner 按业务时间处理。"""

    PAGE: Final = 100

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.sessions = sessions
        self.loop = asyncio.get_running_loop()

    def batch(self, ops: Iterable[Op]) -> list[Result]:
        """仅供 SDK 在线程池调用，同事件循环必须使用 abatch，避免阻塞自己。"""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is self.loop:
            raise RuntimeError("请在事件循环使用 abatch")
        return asyncio.run_coroutine_threadsafe(self.abatch(ops), self.loop).result()

    async def abatch(self, ops: Iterable[Op]) -> list[Result]:
        """顺序保留同批次读后写和写后读；失败整批回滚。"""
        results: list[Result] = []
        async with self.sessions.begin() as session:
            for op in ops:
                if isinstance(op, (GetOp, PutOp)):
                    results.append(await self._item(session, op))
                elif isinstance(op, SearchOp):
                    results.append(await self._search(session, op))
                else:
                    results.append(await self._namespaces(session, op))
        return results

    async def _item(self, session: AsyncSession, op: GetOp | PutOp) -> Item | None:
        key = sha256(_encode((*op.namespace, op.key)).encode()).digest()
        stmt = select(MemoryItem).where(MemoryItem.identity_hash == key)
        if isinstance(op, PutOp):
            if op.ttl is not None:
                raise ValueError("Store 不支持原生 TTL")
            stmt = stmt.with_hint(MemoryItem, LockHints.UPSERT, "mssql").execution_options(
                populate_existing=True
            )
        row = await session.scalar(stmt)
        if row is not None and (row.namespace != _encode(op.namespace) or row.item_key != op.key):
            raise ValueError("Store 键摘要冲突")
        if isinstance(op, GetOp):
            if row is None:
                return None
            return Item(
                namespace=op.namespace,
                key=op.key,
                value=json.loads(row.content),
                created_at=row.created_at.replace(tzinfo=UTC),
                updated_at=row.updated_at.replace(tzinfo=UTC),
            )
        if op.value is None:
            if row is not None:
                await session.delete(row)
        else:
            now = await database_now(session)
            if row is None:
                row = MemoryItem(
                    identity_hash=key,
                    namespace=_encode(op.namespace),
                    namespace_hash=sha256(_encode(op.namespace).encode()).digest(),
                    item_key=op.key,
                    created_at=now,
                )
                session.add(row)
            row.updated_at = now
            row.content = json.dumps(dict(op.value), ensure_ascii=False, allow_nan=False)
        return None

    async def search_exact(
        self, namespace: tuple[str, ...], *, limit: int, offset: int
    ) -> list[SearchItem]:
        """平台已授权的完整命名空间走复合索引，清理器及 SDK 的前缀搜索仍包含子空间。"""
        async with self.sessions() as session:
            return await self._search(
                session, SearchOp(namespace, limit=limit, offset=offset), exact=True
            )

    async def _search(
        self, session: AsyncSession, op: SearchOp, *, exact: bool = False
    ) -> list[SearchItem]:
        if op.query:
            raise ValueError("未配置向量检索")
        stmt = select(MemoryItem).order_by(
            MemoryItem.updated_at.desc(), MemoryItem.identity_hash.desc()
        )
        if op.namespace_prefix:
            prefix = _encode(op.namespace_prefix)
            match: ColumnElement[bool] = (
                MemoryItem.namespace_hash == sha256(prefix.encode()).digest()
            ) & (MemoryItem.namespace == prefix)
            if not exact:
                match = or_(
                    match, func.left(MemoryItem.namespace, func.len(prefix)) == prefix[:-1] + ","
                )
            stmt = stmt.where(match)
        offset = 0 if op.filter else op.offset
        remaining = op.offset if op.filter else 0
        items: list[SearchItem] = []
        while len(items) < op.limit:
            size = self.PAGE if op.filter else min(self.PAGE, op.limit - len(items))
            rows = (await session.scalars(stmt.offset(offset).limit(size))).all()
            for row in rows:
                value = json.loads(row.content)
                if op.filter and any(
                    k not in value or not compare(value[k], v) for k, v in op.filter.items()
                ):
                    continue
                if remaining:
                    remaining -= 1
                    continue
                items.append(
                    SearchItem(
                        namespace=tuple(json.loads(row.namespace)),
                        key=row.item_key,
                        value=value,
                        created_at=row.created_at.replace(tzinfo=UTC),
                        updated_at=row.updated_at.replace(tzinfo=UTC),
                    )
                )
                if len(items) == op.limit:
                    break
            offset += len(rows)
            if len(rows) < size:
                break
        return items

    async def _namespaces(
        self, session: AsyncSession, op: ListNamespacesOp
    ) -> list[tuple[str, ...]]:
        # JSON 字符串顺序与元组字典序不同。按页归并前 offset+limit 个唯一前缀，
        # 防止转义字符、子空间和 max_depth 截断使平台跨页漏项。
        if op.limit <= 0:
            return []
        if any(
            condition.match_type not in ("prefix", "suffix")
            for condition in op.match_conditions or ()
        ):
            raise ValueError("命名空间只支持前缀或后缀过滤")
        stmt = select(MemoryItem.namespace).distinct().order_by(MemoryItem.namespace)
        size = op.offset + op.limit
        best: list[tuple[str, ...]] = []
        # 以数据库的二进制排序推进游标，最终输出仍按解码后的 Python 元组排序。
        page = stmt
        while True:
            rows = (await session.scalars(page.limit(self.PAGE))).all()
            candidates = set(best)
            for value in rows:
                namespace = tuple(json.loads(value))
                if _match(namespace, op):
                    candidates.add(namespace[: op.max_depth])
            best = sorted(candidates)[:size]
            if len(rows) < self.PAGE:
                return best[op.offset :]
            page = stmt.where(MemoryItem.namespace > rows[-1])
