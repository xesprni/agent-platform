"""名单独立查询用例；权威修订隔离缓存，网络等待不持有业务事务。"""

import asyncio
from typing import Final

from pydantic import JsonValue

from agent_platform.adapters.connectors.base import remaining_seconds
from agent_platform.bootstrap.database import Database, aware, database_now
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.lists.cache import MembershipCache, NoMembershipCache
from agent_platform.modules.lists.contracts import (
    ListMatchResult,
    MatchListQuery,
    PolicyListBinding,
)
from agent_platform.modules.lists.keys import ListKeyCodec
from agent_platform.modules.lists.service import ListService
from agent_platform.shared.contracts import DomainError, ExecutionContext


class ListCacheKeys:
    """名单缓存命名空间与业务结果投递回执隔离。"""

    NAMESPACE: Final = "__ap_lists:v1"


class ListQueryService:
    """对外原文需 DATA_READ，正式策略凭固定绑定及可信 EXECUTE 使用内部查询。"""

    def __init__(self, database: Database, cache: MembershipCache | None = None) -> None:
        self.database = database
        self.cache = cache if cache is not None else NoMembershipCache()

    async def match(self, list_id: str, query: MatchListQuery, actor: Actor) -> ListMatchResult:
        """HTTP/工具适配的独立用例，不适合放入 Agent 已持锁的父事务。"""
        actor.require(Permission.READ)
        actor.require(Permission.DATA_READ)
        return await self._query(list_id, query, actor.tenant_id)

    async def lookup(
        self, binding: PolicyListBinding, values: dict[str, JsonValue], context: ExecutionContext
    ) -> ListMatchResult:
        """策略执行权限独立于读取原文权限；资源来自固定 bundle，不来自模型。"""
        if Permission.EXECUTE not in context.permissions:
            raise DomainError("FORBIDDEN", "当前身份缺少策略执行权限", 403)
        remaining = remaining_seconds(context)
        try:
            async with asyncio.timeout(remaining):
                return await self._query(
                    binding.list_id,
                    MatchListQuery(values=values, binding=binding),
                    context.tenant_id,
                )
        except TimeoutError as error:
            raise DomainError("DEADLINE_EXCEEDED", "名单查询超过运行截止时间", 408) from error

    @staticmethod
    def _key(
        tenant_id: str, list_id: str, revision: int, contract_digest: str, query_digest: str
    ) -> str:
        """业务值只以摘要出现在 key 中，身份与修订均不可省略。"""
        return f"{ListCacheKeys.NAMESPACE}:{tenant_id}:{list_id}:{revision}:{contract_digest}:{query_digest}"

    async def _query(self, list_id: str, query: MatchListQuery, tenant_id: str) -> ListMatchResult:
        # 首次短事务仅确定权威身份与修订；Redis 不在该事务中等待。
        async with self.database.sessions.begin() as session:
            service = ListService(session, autocommit=False)
            row = await service.repository.get(list_id, tenant_id)
            definition = service.require_binding(row, query.binding)
            values = ListKeyCodec.validate(definition, query.values, match_only=True)
            query_digest = ListKeyCodec.digest(definition, values)
            data_revision = row.data_revision
            revision = row.revision
            kind = row.kind
            contract_digest = (
                query.binding.contract_digest if query.binding else row.contract_digest
            )
            now = aware(await database_now(session))
            key = self._key(tenant_id, list_id, data_revision, contract_digest, query_digest)
        cached = await self.cache.get(key)
        if (
            cached is not None
            and cached.list_id == list_id
            and cached.data_revision == data_revision
            and cached.revision == revision
            and cached.list_kind.value == kind
            and cached.contract_digest == contract_digest
            and cached.query_digest == query_digest
            and (cached.expires_at is None or cached.expires_at > now)
        ):
            return cached.model_copy(update={"queried_at": now})
        # READ COMMITTED 下重新锁定名单，生成与成员正文一致的新修订证据。
        async with self.database.sessions.begin() as session:
            result = await ListService(session, autocommit=False).lookup(list_id, query, tenant_id)
        await self.cache.put(
            self._key(
                tenant_id,
                list_id,
                result.data_revision,
                result.contract_digest,
                result.query_digest,
            ),
            result,
        )
        return result
