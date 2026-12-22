"""消息目录与证据读取；摘要查询不加载原始字节，不产生外部副作用。"""

import base64
from datetime import UTC

from sqlalchemy import ColumnElement, and_, case, exists, func, literal, or_, select
from sqlalchemy.orm import undefer

from agent_platform.adapters.kafka.models import (
    InboxStatus,
    KafkaInbox,
    KafkaMessageAttempt,
    KafkaMessageOperation,
)
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.kafka_triggers.models import KafkaMessageRoute
from agent_platform.modules.messages.contracts import StorageStatus
from agent_platform.modules.messages.projections import (
    attempt_views,
    message_views,
    operation_views,
)
from agent_platform.modules.messages.routing import (
    RouteSummary,
    partial_condition,
    route_conditions,
    route_exists,
    route_summaries,
)
from agent_platform.modules.messages.schemas import (
    MessageAttemptResponse,
    MessageHeaderResponse,
    MessageOperationResponse,
    MessagePage,
    MessagePayloadResponse,
    MessageQuery,
    MessageResponse,
    MessageStatistics,
)
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError


class MessageReader:
    """所有目录均先租户过滤再分页，正文仅在独立入口加载。"""

    def __init__(self, database: Database) -> None:
        self.database = database

    @staticmethod
    def conditions(query: MessageQuery, actor: Actor) -> list[ColumnElement[bool]]:
        """构建可复用过滤；旧消息策略通过固定 run 关联兼容读取。"""
        effective_policy = func.coalesce(KafkaInbox.policy_id, Run.policy_id)
        conditions: list[ColumnElement[bool]] = [KafkaInbox.tenant_id == actor.tenant_id]
        legacy: list[ColumnElement[bool]] = [KafkaInbox.subscription_id.is_(None)]
        if query.policy_id:
            legacy.append(
                effective_policy.in_(
                    select(Policy.id).where(Policy.uid == parse_public_uid(query.policy_id))
                )
            )
        if query.unclassified:
            legacy.append(effective_policy.is_(None))
        if query.status:
            legacy.append(KafkaInbox.status == query.status)
        if query.trigger_id or query.route_id:
            legacy.append(KafkaInbox.id.is_(None))
        managed: list[ColumnElement[bool]] = [
            KafkaInbox.subscription_id.is_not(None),
            route_exists(route_conditions(query, actor.tenant_id)),
        ]
        if query.unclassified:
            managed.append(KafkaInbox.id.is_(None))
        if query.status == InboxStatus.PARTIAL:
            managed.append(partial_condition(query, actor.tenant_id))
        ignored = and_(
            KafkaInbox.subscription_id.is_not(None),
            KafkaInbox.status == InboxStatus.IGNORED,
            literal(not any((query.trigger_id, query.route_id, query.policy_id))),
            literal(query.status in (None, InboxStatus.IGNORED)),
        )
        conditions.append(or_(and_(*legacy), and_(*managed), ignored))
        if query.topic:
            # 历史列沿用数据库默认CI排序规则，但Kafka Topic身份必须区分大小写。
            conditions.append(KafkaInbox.topic.collate("utf8mb4_bin") == query.topic)
        if query.source_id:
            conditions.append(KafkaInbox.source_id == query.source_id)
        if query.created_from:
            conditions.append(
                KafkaInbox.created_at >= query.created_from.astimezone(UTC).replace(tzinfo=None)
            )
        if query.created_to:
            conditions.append(
                KafkaInbox.created_at <= query.created_to.astimezone(UTC).replace(tzinfo=None)
            )
        return conditions

    async def list(
        self, query: MessageQuery, actor: Actor, *, run_id: str | None = None
    ) -> MessagePage[MessageResponse]:
        """按策略/状态/时间查询；run_id 仅来自已验证可见运行的入口。"""
        actor.require(Permission.READ)
        conditions = self.conditions(query, actor)
        if run_id:
            conditions.append(
                or_(
                    KafkaInbox.run_id.in_(
                        select(Run.id).where(Run.uid == parse_public_uid(run_id))
                    ),
                    exists(
                        select(KafkaMessageOperation.id).where(
                            KafkaMessageOperation.message_id == KafkaInbox.id,
                            KafkaMessageOperation.tenant_id == actor.tenant_id,
                            KafkaMessageOperation.run_id.in_(
                                select(Run.id).where(Run.uid == parse_public_uid(run_id))
                            ),
                        )
                    ),
                )
            )
        policy_id = func.coalesce(KafkaInbox.policy_id, Run.policy_id)
        query_base = (
            select(
                KafkaInbox,
                Policy.name,
                policy_id,
                func.coalesce(KafkaInbox.scenario, Run.scenario),
            )
            .outerjoin(Run, (Run.id == KafkaInbox.run_id) & (Run.tenant_id == actor.tenant_id))
            .outerjoin(Policy, (Policy.id == policy_id) & (Policy.tenant_id == actor.tenant_id))
            .where(*conditions)
        )
        async with self.database.sessions() as session:
            if (
                run_id
                and await session.scalar(
                    select(Run.id).where(
                        Run.uid == parse_public_uid(run_id), RunService.visible_condition(actor)
                    )
                )
                is None
            ):
                raise DomainError("NOT_FOUND", "运行不存在", 404)
            rows = (
                await session.execute(
                    query_base.order_by(KafkaInbox.created_at.desc(), KafkaInbox.id.desc())
                    .limit(query.limit)
                    .offset(query.offset)
                )
            ).all()
            total = await session.scalar(
                select(func.count())
                .select_from(KafkaInbox)
                .outerjoin(Run, (Run.id == KafkaInbox.run_id) & (Run.tenant_id == actor.tenant_id))
                .where(*conditions)
            )
            summaries = await route_summaries(
                session, [row.id for row, *_ in rows if row.subscription_id is not None]
            )
            views = await message_views(session, [row for row, *_ in rows])
            items = [
                summaries.get(row.id, RouteSummary()).apply(view)
                for (row, *_), view in zip(rows, views, strict=True)
            ]
            return MessagePage[MessageResponse](items=items, total=total or 0)

    async def statistics(self, query: MessageQuery, actor: Actor) -> MessageStatistics:
        """聚合只扫描元数据；范围与目录相同，不跨租户统计或加载 BLOB。"""
        actor.require(Permission.READ)
        selected_routes = route_conditions(query, actor.tenant_id)
        pending = or_(
            and_(
                KafkaInbox.subscription_id.is_(None),
                KafkaInbox.status.in_([InboxStatus.RECEIVED, InboxStatus.SUBMIT_RETRY_WAIT]),
            ),
            and_(
                KafkaInbox.subscription_id.is_not(None),
                route_exists(
                    [
                        *selected_routes,
                        KafkaMessageRoute.status.in_(
                            [InboxStatus.RECEIVED, InboxStatus.SUBMIT_RETRY_WAIT]
                        ),
                    ]
                ),
            ),
        )
        rejected = or_(
            and_(KafkaInbox.subscription_id.is_(None), KafkaInbox.status == InboxStatus.REJECTED),
            and_(
                KafkaInbox.subscription_id.is_not(None),
                route_exists([*selected_routes, KafkaMessageRoute.status == InboxStatus.REJECTED]),
            ),
        )
        async with self.database.sessions() as session:
            row = (
                await session.execute(
                    select(
                        func.count(KafkaInbox.id),
                        func.coalesce(
                            func.sum(
                                case(
                                    (
                                        KafkaInbox.storage_status == StorageStatus.AVAILABLE,
                                        func.coalesce(KafkaInbox.payload_size, 0)
                                        + func.coalesce(KafkaInbox.metadata_size, 0),
                                    ),
                                    else_=0,
                                )
                            ),
                            0,
                        ),
                        func.coalesce(func.sum(case((pending, 1), else_=0)), 0),
                        func.coalesce(
                            func.sum(case((rejected, 1), else_=0)),
                            0,
                        ),
                        func.coalesce(
                            func.sum(
                                case(
                                    (KafkaInbox.storage_status != StorageStatus.AVAILABLE, 1),
                                    else_=0,
                                )
                            ),
                            0,
                        ),
                        func.min(case((pending, KafkaInbox.created_at), else_=None)),
                    )
                    .select_from(KafkaInbox)
                    .outerjoin(
                        Run, (Run.id == KafkaInbox.run_id) & (Run.tenant_id == actor.tenant_id)
                    )
                    .where(*self.conditions(query, actor))
                )
            ).one()
            message_ids = (
                select(KafkaInbox.id)
                .outerjoin(Run, (Run.id == KafkaInbox.run_id) & (Run.tenant_id == actor.tenant_id))
                .where(*self.conditions(query, actor))
            )
            route_totals = (
                await session.execute(
                    select(
                        func.count(),
                        func.coalesce(
                            func.sum(
                                case(
                                    (
                                        KafkaMessageRoute.status.in_(
                                            [InboxStatus.RECEIVED, InboxStatus.SUBMIT_RETRY_WAIT]
                                        ),
                                        1,
                                    ),
                                    else_=0,
                                )
                            ),
                            0,
                        ),
                        func.coalesce(
                            func.sum(
                                case((KafkaMessageRoute.status == InboxStatus.REJECTED, 1), else_=0)
                            ),
                            0,
                        ),
                    ).where(
                        KafkaMessageRoute.message_id.in_(message_ids),
                        *route_conditions(query, actor.tenant_id),
                    )
                )
            ).one()
            return MessageStatistics(
                total_routes=route_totals[0],
                pending_routes=int(route_totals[1]),
                rejected_routes=int(route_totals[2]),
                total_messages=row[0],
                stored_bytes=int(row[1]),
                pending_messages=int(row[2]),
                rejected_messages=int(row[3]),
                unavailable_payloads=int(row[4]),
                oldest_pending_at=row[5],
            )

    async def get(self, message_id: str, actor: Actor) -> MessageResponse:
        """详情摘要沿用列表的历史归属规则，不回填历史列。"""
        actor.require(Permission.READ)
        async with self.database.sessions() as session:
            row = await session.scalar(
                select(KafkaInbox).where(
                    KafkaInbox.uid == parse_public_uid(message_id),
                    KafkaInbox.tenant_id == actor.tenant_id,
                )
            )
            if row is None:
                raise DomainError("NOT_FOUND", "消息不存在", 404)
            result = (await message_views(session, [row]))[0]
            if row.subscription_id is not None:
                summaries = await route_summaries(session, [row.id])
                return summaries.get(row.id, RouteSummary()).apply(result)
            return result

    async def payload(self, message_id: str, actor: Actor) -> MessagePayloadResponse:
        """保留二进制和 tombstone；无法解码 UTF8 时不做有损替换。"""
        actor.require(Permission.READ)
        actor.require(Permission.DATA_READ)
        async with self.database.sessions() as session:
            row = await session.scalar(
                select(KafkaInbox)
                .options(
                    undefer(KafkaInbox.raw_value),
                    undefer(KafkaInbox.raw_key),
                    undefer(KafkaInbox.raw_headers),
                )
                .where(
                    KafkaInbox.uid == parse_public_uid(message_id),
                    KafkaInbox.tenant_id == actor.tenant_id,
                )
            )
            if row is None:
                raise DomainError("NOT_FOUND", "消息不存在", 404)
            value_text = None
            if row.raw_value is not None:
                try:
                    value_text = row.raw_value.decode("utf-8")
                except UnicodeDecodeError:
                    pass
            return MessagePayloadResponse(
                message_id=row.uid,
                storage_status=row.storage_status,
                value_base64=self._encode(row.raw_value),
                value_text=value_text,
                key_base64=self._encode(row.raw_key),
                headers=[
                    MessageHeaderResponse(
                        key=header["key"] or "", value_base64=header["value_base64"]
                    )
                    for header in (row.raw_headers or [])
                ],
                payload_size=row.payload_size,
                metadata_size=row.metadata_size,
            )

    async def operations(
        self, message_id: str, query: MessageQuery, actor: Actor
    ) -> MessagePage[MessageOperationResponse]:
        """独立分页读取关联运行与人工操作；不会重新执行任何操作。"""
        await self.get(message_id, actor)
        async with self.database.sessions() as session:
            conditions = [
                KafkaMessageOperation.message_id.in_(
                    select(KafkaInbox.id).where(KafkaInbox.uid == parse_public_uid(message_id))
                ),
                KafkaMessageOperation.tenant_id == actor.tenant_id,
            ]
            if query.route_id:
                route = await session.scalar(
                    select(KafkaMessageRoute.id).where(
                        KafkaMessageRoute.uid == parse_public_uid(query.route_id),
                        KafkaMessageRoute.message_id.in_(
                            select(KafkaInbox.id).where(
                                KafkaInbox.uid == parse_public_uid(message_id)
                            )
                        ),
                        KafkaMessageRoute.tenant_id == actor.tenant_id,
                    )
                )
                if route is None:
                    raise DomainError("MESSAGE_ROUTE_NOT_FOUND", "策略记录不属于当前消息", 404)
                conditions.append(KafkaMessageOperation.route_id == route)
            rows = (
                await session.scalars(
                    select(KafkaMessageOperation)
                    .where(*conditions)
                    .order_by(
                        KafkaMessageOperation.created_at.desc(), KafkaMessageOperation.id.desc()
                    )
                    .limit(query.limit)
                    .offset(query.offset)
                )
            ).all()
            total = await session.scalar(
                select(func.count()).select_from(KafkaMessageOperation).where(*conditions)
            )
            return MessagePage[MessageOperationResponse](
                items=await operation_views(session, rows),
                total=total or 0,
            )

    async def attempts(
        self, message_id: str, query: MessageQuery, actor: Actor
    ) -> MessagePage[MessageAttemptResponse]:
        """只读取已持久提交尝试；旧记录没有尝试时返回空集合。"""
        await self.get(message_id, actor)
        async with self.database.sessions() as session:
            conditions = [
                KafkaMessageAttempt.message_id.in_(
                    select(KafkaInbox.id).where(KafkaInbox.uid == parse_public_uid(message_id))
                ),
                KafkaMessageAttempt.tenant_id == actor.tenant_id,
            ]
            rows = (
                await session.scalars(
                    select(KafkaMessageAttempt)
                    .where(*conditions)
                    .order_by(KafkaMessageAttempt.attempt.desc())
                    .limit(query.limit)
                    .offset(query.offset)
                )
            ).all()
            total = await session.scalar(
                select(func.count()).select_from(KafkaMessageAttempt).where(*conditions)
            )
            return MessagePage[MessageAttemptResponse](
                items=await attempt_views(session, rows), total=total or 0
            )

    @staticmethod
    def _encode(value: bytes | None) -> str | None:
        return base64.b64encode(value).decode("ascii") if value is not None else None
