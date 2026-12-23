"""投递的领取、确认、分页和人工补投；任何外部I/O均由worker在事务外完成。"""

import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum, auto
from typing import Final

from sqlalchemy import ColumnElement, String, and_, case, cast, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.adapters.delivery.sinks import SinkRequest
from agent_platform.bootstrap.database import Database, aware, database_now
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.deliveries.access import DeliveryLeaseContext
from agent_platform.modules.deliveries.models import (
    DeliveryAttempt,
    DeliveryErrors,
    DeliveryRetry,
    DeliveryStatus,
    ResultDelivery,
)
from agent_platform.modules.deliveries.schemas import (
    DeliveryAttemptResponse,
    DeliveryDetail,
    DeliveryQuery,
    DeliverySummary,
    RetryDeliveryCommand,
)
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.policies.output_contracts import ResultOutput
from agent_platform.modules.policies.schemas import ConnectionSnapshot, JsonObject
from agent_platform.modules.runs.models import Run
from agent_platform.shared.contracts import DomainError, ExecutionContext
from agent_platform.shared.json import digest


class DeliveryDefaults:
    """租约留出平台确认时间；自动恢复耗尽后使用显式永不调度时间。"""

    MESSAGE_PREVIEW_CHARS: Final = 1200
    MESSAGE_BATCH_SIZE: Final = 512
    MAX_MESSAGE_SEARCH_CHARS: Final = 256
    CONFIRMATION_GRACE_SECONDS: Final = 15
    MAX_BACKOFF_SECONDS: Final = 60
    MAX_BACKOFF_EXPONENT: Final = 6
    NEVER_AUTO_RETRY: Final = datetime.max.replace(microsecond=0)


@dataclass(frozen=True, kw_only=True)
class _MessageSearch:
    """同一租户、授权及筛选范围内逐批匹配，内存只留当前批游标和目标页。"""

    tenant_id: str
    message: str
    conditions: tuple[ColumnElement[bool], ...]

    async def page(
        self, session: AsyncSession, *, limit: int, offset: int
    ) -> tuple[list[int], int]:
        """MySQL 保持整次快照。SQL Server 使用读提交快照，游标翻批期间不持有长期共享锁。"""
        if session.get_bind().dialect.name == "mysql":
            await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        ordered = (
            select(ResultDelivery.id, ResultDelivery.created_at)
            .join(Run, Run.id == ResultDelivery.run_id)
            .outerjoin(Policy, Policy.id == ResultDelivery.policy_id)
            .where(*self.conditions)
            .order_by(ResultDelivery.created_at.desc(), ResultDelivery.id.desc())
            .limit(DeliveryDefaults.MESSAGE_BATCH_SIZE)
        )
        matched = cast(ResultDelivery.payload, String).contains(self.message, autoescape=True)
        total = 0
        page: list[int] = []
        window = ordered
        while True:
            # LIMIT 形成不可合并的候选派生表。只为这一批主键匹配完整正文，返回布尔值。
            batch = window.subquery()
            rows = (
                await session.execute(
                    select(
                        batch.c.id, batch.c.created_at, case((matched, 1), else_=0).label("matched")
                    )
                    .select_from(batch)
                    .join(ResultDelivery, ResultDelivery.id == batch.c.id)
                    .where(ResultDelivery.tenant_id == self.tenant_id)
                    .order_by(batch.c.created_at.desc(), batch.c.id.desc())
                )
            ).all()
            for row in rows:
                if row.matched:
                    if offset <= total < offset + limit:
                        page.append(row.id)
                    total += 1
            if len(rows) < DeliveryDefaults.MESSAGE_BATCH_SIZE:
                return page, total
            cursor = rows[-1]
            window = ordered.where(
                or_(
                    ResultDelivery.created_at < cursor.created_at,
                    and_(
                        ResultDelivery.created_at == cursor.created_at,
                        ResultDelivery.id < cursor.id,
                    ),
                )
            )


@dataclass(frozen=True, kw_only=True)
class DeliveryOutcome:
    """一次外发的安全观察：已确认回执或错误及其恢复能力，不包含底层异常。"""

    receipt: JsonObject | None = None
    error_code: str | None = None
    retryable: bool = False
    uncertain: bool = False
    auto_retry_unknown: bool = False

    def __post_init__(self) -> None:
        if self.receipt is not None and self.error_code is not None:
            raise ValueError("投递确认与错误不能同时存在")
        if (self.uncertain or self.retryable) and self.error_code is None:
            raise ValueError("未知或重试观察必须有错误码")
        if self.auto_retry_unknown and not self.uncertain:
            raise ValueError("只有未知结果才能启用自动重试")


@dataclass(frozen=True, kw_only=True)
class DeliveryClaim:
    """服务端生成的租约快照，不能从公开API构造或覆盖。"""

    id: int
    token: str
    attempt: int
    connection: ConnectionSnapshot | None
    context: ExecutionContext
    request: SinkRequest


class ClaimStatus(Enum):
    """空队列才允许休眠，跳过表示已推进一条无需外发的记录。"""

    EMPTY = auto()
    SKIPPED = auto()


class DeliveryService:
    """状态转换集中于短事务，同一次人工确认保留一个幂等回执。"""

    def __init__(self, database: Database) -> None:
        self.database = database

    @staticmethod
    async def _get(
        session: AsyncSession, identifier: str, actor: Actor, *, lock: bool = False
    ) -> ResultDelivery:
        statement = select(ResultDelivery).where(
            ResultDelivery.uid == parse_public_uid(identifier),
            ResultDelivery.tenant_id == actor.tenant_id,
        )
        row = await session.scalar(
            statement.with_for_update().execution_options(populate_existing=True)
            if lock
            else statement
        )
        if row is None:
            raise DomainError("NOT_FOUND", "结果投递不存在", 404)
        return row

    @staticmethod
    async def summary(session: AsyncSession, row: ResultDelivery) -> DeliverySummary:
        """固定事件保留公开运行身份；策略关联由最终 ORM 读取。"""
        policy_uid = (
            await session.scalar(select(Policy.uid).where(Policy.id == row.policy_id))
            if row.policy_id is not None
            else None
        )
        return DeliverySummary(
            id=row.uid,
            run_id=row.public_run_id,
            policy_id=policy_uid,
            policy_version=row.policy_version,
            output_id=row.output_id,
            kind=row.kind,
            event_id=row.event_id,
            status=row.status,
            attempt=row.attempt,
            max_attempts=row.max_attempts,
            error_code=row.error_code,
            next_attempt_at=row.next_attempt_at,
            expires_at=row.expires_at,
            created_at=row.created_at,
            sent_at=row.sent_at,
        )

    async def get(self, identifier: str, actor: Actor) -> DeliveryDetail:
        """读取同租户固定投递详情；原文权限由公开适配入口检查。"""
        actor.require(Permission.READ)
        async with self.database.sessions() as session:
            row = await self._get(session, identifier, actor)
            summary = await self.summary(session, row)
            return DeliveryDetail(
                **summary.model_dump(),
                target=row.target,
                payload=row.payload,
                payload_digest=row.payload_digest,
                redis_command=row.redis_command,
            )

    async def list(self, query: DeliveryQuery, actor: Actor) -> dict[str, object]:
        """按消息/Workflow/时间交集分页；消息预览受data.read保护且最多1200字，不下载完整事件。"""
        actor.require(Permission.READ)
        if not 1 <= query.limit <= 100 or query.offset < 0:
            raise DomainError("INVALID_PAGE", "分页参数超出范围")
        if query.message:
            actor.require(Permission.DATA_READ)
            if len(query.message) > DeliveryDefaults.MAX_MESSAGE_SEARCH_CHARS:
                raise DomainError("INVALID_MESSAGE_SEARCH", "消息内容筛选最长256字")
        if any(
            value is not None and value.tzinfo is None for value in (query.start_at, query.end_at)
        ):
            raise DomainError("INVALID_TIME_RANGE", "时间范围必须包含明确时区")
        if query.start_at and query.end_at and query.start_at > query.end_at:
            raise DomainError("INVALID_TIME_RANGE", "开始时间不能晚于结束时间")
        # 最后一次实际发送尝试；未尝试记录展示待发送，筛选时使用其创建时间。
        send_time = func.coalesce(ResultDelivery.sent_at, ResultDelivery.last_attempt_at)
        filter_time = func.coalesce(send_time, ResultDelivery.created_at)
        conditions: list[ColumnElement[bool]] = [ResultDelivery.tenant_id == actor.tenant_id]
        if query.start_at:
            conditions.append(filter_time >= aware(query.start_at).replace(tzinfo=None))
        if query.end_at:
            conditions.append(filter_time <= aware(query.end_at).replace(tzinfo=None))
        if query.destination_id:
            conditions.append(
                ResultDelivery.destination_uid
                == str(parse_public_uid(query.destination_id))
            )
        for column, value in (
            (
                Policy.uid,
                parse_public_uid(query.policy_id) if query.policy_id is not None else None,
            ),
            (Run.uid, parse_public_uid(query.run_id) if query.run_id is not None else None),
            (ResultDelivery.status, query.status),
            (ResultDelivery.kind, query.kind),
        ):
            if value is not None:
                conditions.append(column == value)
        fields = [
            getattr(ResultDelivery, name)
            for name in DeliverySummary.model_fields
            if name
            not in {"id", "run_id", "policy_id", "policy_name", "message_preview", "send_time"}
        ]
        fields.extend(
            [
                ResultDelivery.uid.label("id"),
                Run.uid.label("run_id"),
                Policy.uid.label("policy_id"),
                Policy.name.label("policy_name"),
                send_time.label("send_time"),
                (
                    func.left(
                        cast(ResultDelivery.payload["result"], String),
                        DeliveryDefaults.MESSAGE_PREVIEW_CHARS,
                    )
                    if Permission.DATA_READ in actor.permissions
                    else literal(None)
                ).label("message_preview"),
            ]
        )
        async with self.database.sessions() as session:
            total: int | None = None
            offset = query.offset
            if query.message:
                search = _MessageSearch(
                    tenant_id=actor.tenant_id, message=query.message, conditions=tuple(conditions)
                )
                ids, total = await search.page(session, limit=query.limit, offset=offset)
                if not ids:
                    return {"items": [], "total": total}
                conditions.append(ResultDelivery.id.in_(ids))
                offset = 0
            rows = (
                (
                    await session.execute(
                        select(*fields)
                        .join(Run, Run.id == ResultDelivery.run_id)
                        .outerjoin(Policy, Policy.id == ResultDelivery.policy_id)
                        .where(*conditions)
                        .order_by(ResultDelivery.created_at.desc(), ResultDelivery.id.desc())
                        .limit(query.limit)
                        .offset(offset)
                    )
                )
                .mappings()
                .all()
            )
            if total is None:
                total = await session.scalar(
                    select(func.count())
                    .select_from(ResultDelivery)
                    .join(Run, Run.id == ResultDelivery.run_id)
                    .outerjoin(Policy, Policy.id == ResultDelivery.policy_id)
                    .where(*conditions)
                )
            return {"items": [dict(row) for row in rows], "total": total or 0}

    async def attempts(
        self, identifier: str, actor: Actor, *, limit: int = 30, offset: int = 0
    ) -> dict[str, object]:
        """只返回归属已授权投递的安全回执，不包含原始消息或租约令牌。"""
        actor.require(Permission.READ)
        if not 1 <= limit <= 100 or offset < 0:
            raise DomainError("INVALID_PAGE", "分页参数超出范围")
        async with self.database.sessions() as session:
            delivery = await self._get(session, identifier, actor)
            rows = (
                await session.scalars(
                    select(DeliveryAttempt)
                    .where(DeliveryAttempt.delivery_id == delivery.id)
                    .order_by(DeliveryAttempt.attempt.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
            total = await session.scalar(
                select(func.count())
                .select_from(DeliveryAttempt)
                .where(DeliveryAttempt.delivery_id == delivery.id)
            )
            return {
                "items": [
                    DeliveryAttemptResponse(
                        id=row.uid,
                        attempt=row.attempt,
                        status=row.status,
                        started_at=row.started_at,
                        ended_at=row.ended_at,
                        error_code=row.error_code,
                        receipt=row.receipt,
                    )
                    for row in rows
                ],
                "total": total or 0,
            }

    async def retry(
        self, identifier: str, command: RetryDeliveryCommand, actor: Actor
    ) -> DeliverySummary:
        """扩展一次有限发送预算；未知非幂等中间状态和已过期Redis事件不能补写。"""
        actor.require(Permission.READ)
        actor.require(Permission.EXECUTE)
        fingerprint = digest({"delivery_id": identifier, **command.model_dump()})
        async with self.database.sessions.begin() as session:
            row = await self._get(session, identifier, actor, lock=True)
            previous = await session.scalar(
                select(DeliveryRetry).where(
                    DeliveryRetry.tenant_id == actor.tenant_id,
                    DeliveryRetry.actor_id == actor.internal_id,
                    DeliveryRetry.idempotency_key == command.idempotency_key,
                )
            )
            if previous is not None:
                if previous.request_digest != fingerprint:
                    raise DomainError("IDEMPOTENCY_CONFLICT", "补投幂等键已用于不同请求", 409)
                return DeliverySummary.model_validate(previous.response)
            now = await database_now(session)
            if row.status in {DeliveryStatus.SENT, DeliveryStatus.EXPIRED} or (
                row.expires_at is not None and row.expires_at <= now
            ):
                raise DomainError("DELIVERY_NOT_RETRYABLE", "已发送或已过期结果不能再次补投", 409)
            if row.status in {DeliveryStatus.PENDING, DeliveryStatus.RETRY_WAIT} or (
                row.status == DeliveryStatus.SENDING
                and row.lease_until is not None
                and row.lease_until > now
            ):
                raise DomainError("DELIVERY_BUSY", "结果正在等待或执行投递", 409)
            if row.error_code in {
                "REDIS_WRITE_UNKNOWN",
                "OUTPUT_FIELD_MISSING",
                "OUTPUT_KEY_TYPE",
                "OUTPUT_KEY_INVALID",
                "OUTPUT_KEY_RESERVED",
                "OUTPUT_FIELD_COLLISION",
                "OUTPUT_CASE_MISSING",
                "OUTPUT_BODY_TYPE",
                "OUTPUT_HASH_INVALID",
                "OUTPUT_SCHEMA_MISMATCH",
                "OUTPUT_SCORE_TYPE",
                "PAYLOAD_TOO_LARGE",
                "DESTINATION_DISABLED",
                "DESTINATION_CONNECTION_DISABLED",
                DeliveryErrors.WALLET_CONTRACT,
            }:
                raise DomainError(
                    "DELIVERY_RECONCILIATION_REQUIRED",
                    "固定映射无效或存在未确认追加，需核验后重新处理",
                    409,
                )
            if row.target.get("blocked"):
                raise DomainError(
                    "DESTINATION_DISABLED",
                    "投递目标已停用或连接已停用，不能补投",
                    409,
                )
            if self._legacy_mysql_target(row):
                raise DomainError(
                    DeliveryErrors.MYSQL_LEGACY_TARGET,
                    "旧外部 MySQL 目标需发布新修订后重新执行",
                    409,
                )
            output = ResultOutput.model_validate(row.target["output"])
            row.status, row.error_code = DeliveryStatus.PENDING, None
            row.max_attempts = row.attempt + output.max_attempts
            row.deadline = now + timedelta(seconds=output.retry_deadline_seconds)
            row.next_attempt_at = now
            row.token, row.lease_until = None, None
            response = await self.summary(session, row)
            session.add(
                DeliveryRetry(
                    tenant_id=actor.tenant_id,
                    actor_id=actor.internal_id,
                    delivery_id=row.id,
                    idempotency_key=command.idempotency_key,
                    request_digest=fingerprint,
                    response=response.model_dump(mode="json"),
                )
            )
            record_audit(
                session,
                actor,
                AuditEvent(
                    action="delivery.retry",
                    resource_id=row.uid,
                    payload={"run_id": row.public_run_id, "reason": command.reason},
                ),
            )
            return response

    @staticmethod
    def _legacy_mysql_target(row: ResultDelivery) -> bool:
        """旧外部目标只保留证据，不将历史投递解释为同库写入命令。"""
        output = row.target.get("output")
        return row.kind == "mysql" and (
            row.target.get("connection") is not None
            or (isinstance(output, dict) and output.get("connection_ref") is not None)
        )

    async def claim(self, *, distinguish: bool = False) -> DeliveryClaim | ClaimStatus | None:
        """兼容原单次领取接口，工作循环显式区分跳过和空队列。"""
        result = await self._claim()
        if not distinguish and isinstance(result, ClaimStatus):
            return None
        return result

    async def _claim(self) -> DeliveryClaim | ClaimStatus:
        """每次只领取一个目标，按数据库时钟恢复过期租约且限制累计预算。"""
        async with self.database.sessions.begin() as session:
            now = await database_now(session)
            row = await session.scalar(
                select(ResultDelivery)
                .where(
                    or_(
                        ResultDelivery.status.in_(
                            [DeliveryStatus.PENDING, DeliveryStatus.RETRY_WAIT]
                        ),
                        (ResultDelivery.status == DeliveryStatus.UNKNOWN)
                        & (ResultDelivery.error_code != "REDIS_WRITE_UNKNOWN"),
                        (ResultDelivery.status == DeliveryStatus.SENDING)
                        & (ResultDelivery.lease_until <= now),
                    ),
                    ResultDelivery.next_attempt_at <= now,
                )
                .order_by(ResultDelivery.next_attempt_at, ResultDelivery.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if row is None:
                return ClaimStatus.EMPTY
            output_snapshot = row.target.get("output")
            output_kind = (
                output_snapshot.get("kind")
                if isinstance(output_snapshot, dict)
                else None
            )
            expired_lease = row.status == DeliveryStatus.SENDING
            if row.status == DeliveryStatus.SENDING:
                old = await session.scalar(
                    select(DeliveryAttempt).where(
                        DeliveryAttempt.delivery_id == row.id,
                        DeliveryAttempt.attempt == row.attempt,
                    )
                )
                if old is not None:
                    old.status, old.error_code, old.ended_at = (
                        DeliveryStatus.UNKNOWN,
                        "DELIVERY_LEASE_EXPIRED",
                        now,
                    )
                # An HTTP/WebSocket request may have reached its peer before the
                # worker died. An expired lease is therefore unknown and must
                # never be claimed for an automatic resend. Broker/Redis/MySQL
                # outputs retain their prior recovery contract and can be
                # re-claimed after clearing the stale lease.
                if output_kind in {"http", "websocket"}:
                    row.status = DeliveryStatus.UNKNOWN
                    row.error_code = "DELIVERY_LEASE_EXPIRED"
                    row.next_attempt_at = DeliveryDefaults.NEVER_AUTO_RETRY
                    row.token, row.lease_until = None, None
                    return ClaimStatus.SKIPPED
                row.status = DeliveryStatus.PENDING
                row.error_code = None
                row.next_attempt_at = now
                row.token, row.lease_until = None, None
            if row.status == DeliveryStatus.UNKNOWN and output_kind in {"http", "websocket"}:
                # Old rows may still carry a due UNKNOWN schedule from before
                # the no-resend rule. Freeze them on first observation.
                row.next_attempt_at = DeliveryDefaults.NEVER_AUTO_RETRY
                row.token, row.lease_until = None, None
                return ClaimStatus.SKIPPED
            if row.expires_at is not None and row.expires_at <= now:
                row.status, row.error_code = DeliveryStatus.EXPIRED, "OUTPUT_EXPIRED"
                row.token, row.lease_until = None, None
                return ClaimStatus.SKIPPED
            blocked = row.target.get("blocked")
            if isinstance(blocked, str) and blocked:
                row.status = DeliveryStatus.FAILED
                row.error_code = blocked
                row.next_attempt_at = DeliveryDefaults.NEVER_AUTO_RETRY
                row.token, row.lease_until = None, None
                return ClaimStatus.SKIPPED
            if row.deadline <= now or row.attempt >= row.max_attempts:
                if expired_lease:
                    row.status = DeliveryStatus.UNKNOWN
                elif row.status != DeliveryStatus.UNKNOWN:
                    row.status = DeliveryStatus.FAILED
                row.error_code = row.error_code or "DELIVERY_BUDGET_EXHAUSTED"
                # 自动恢复耗尽后不反复选中UNKNOWN；保留事实并将next_attempt移至明确远期。
                row.next_attempt_at = DeliveryDefaults.NEVER_AUTO_RETRY
                row.token, row.lease_until = None, None
                return ClaimStatus.SKIPPED
            if self._legacy_mysql_target(row):
                # 不改写固定 target/payload；只停止旧目标的自动恢复。
                row.status = (
                    DeliveryStatus.UNKNOWN
                    if row.status in {DeliveryStatus.UNKNOWN, DeliveryStatus.SENDING}
                    else DeliveryStatus.FAILED
                )
                row.error_code = DeliveryErrors.MYSQL_LEGACY_TARGET
                row.next_attempt_at = DeliveryDefaults.NEVER_AUTO_RETRY
                row.token, row.lease_until = None, None
                return ClaimStatus.SKIPPED
            output = ResultOutput.model_validate(row.target["output"])
            row.last_attempt_at = now
            row.attempt += 1
            row.token = secrets.token_hex(24)
            row.lease_until = now + timedelta(
                seconds=output.timeout_seconds + DeliveryDefaults.CONFIRMATION_GRACE_SECONDS
            )
            row.status = DeliveryStatus.SENDING
            session.add(
                DeliveryAttempt(
                    delivery_id=row.id,
                    attempt=row.attempt,
                    status=DeliveryStatus.SENDING,
                    started_at=now,
                )
            )
            actor_uid = await session.scalar(
                select(Identity.uid).where(Identity.id == row.actor_id)
            )
            if actor_uid is None:
                raise DomainError("IDENTITY_NOT_FOUND", "投递身份不存在", 404)
            frozen_key = row.target.get("kafka_key")
            return DeliveryClaim(
                id=row.id,
                token=row.token,
                attempt=row.attempt,
                connection=(
                    ConnectionSnapshot.model_validate(row.target["connection"])
                    if output.kind != "mysql"
                    else None
                ),
                context=DeliveryLeaseContext(
                    delivery_id=row.uid,
                    tenant_id=row.tenant_id,
                    actor_id=actor_uid,
                    run_id=row.public_run_id,
                    deadline=aware(row.lease_until),
                    as_of_time=aware(now),
                    attempt_token=row.token,
                    workload="result.delivery",
                ),
                request=SinkRequest(
                    delivery_id=row.uid,
                    tenant_id=row.tenant_id,
                    event_id=row.event_id,
                    payload=row.payload,
                    payload_digest=row.payload_digest,
                    output=output,
                    redis_command=row.redis_command,
                    expires_at=row.expires_at,
                    kafka_key=frozen_key if isinstance(frozen_key, str) else None,
                ),
            )

    async def finish(self, claim: DeliveryClaim, outcome: DeliveryOutcome) -> bool:
        """迟到确认不能覆盖新租约；未确认外部写入保留UNKNOWN并依据幂等能力恢复。"""
        receipt, error_code = outcome.receipt, outcome.error_code
        retryable, uncertain = outcome.retryable, outcome.uncertain
        async with self.database.sessions.begin() as session:
            row = await session.scalar(
                select(ResultDelivery)
                .where(
                    ResultDelivery.id == claim.id,
                    ResultDelivery.tenant_id == claim.context.tenant_id,
                )
                .with_for_update()
            )
            now = await database_now(session)
            if (
                row is None
                or row.token != claim.token
                or row.attempt != claim.attempt
                or row.status != DeliveryStatus.SENDING
                or row.lease_until is None
                or row.lease_until <= now
            ):
                return False
            attempt = await session.scalar(
                select(DeliveryAttempt).where(
                    DeliveryAttempt.delivery_id == row.id, DeliveryAttempt.attempt == claim.attempt
                )
            )
            if error_code is None:
                row.status, row.sent_at = DeliveryStatus.SENT, now
            elif error_code == "OUTPUT_EXPIRED":
                row.status = DeliveryStatus.EXPIRED
            elif uncertain:
                # 不确定的外部写入永远不能伪装成 FAILED。只有明确支持
                # 幂等恢复的可重试错误才能进入 RETRY_WAIT，否则保留 UNKNOWN。
                if outcome.auto_retry_unknown and retryable and row.attempt < row.max_attempts and now < row.deadline:
                    row.status = DeliveryStatus.RETRY_WAIT
                else:
                    row.status = DeliveryStatus.UNKNOWN
            elif retryable and row.attempt < row.max_attempts and now < row.deadline:
                row.status = DeliveryStatus.RETRY_WAIT
            else:
                row.status = DeliveryStatus.FAILED
            row.error_code = error_code
            row.next_attempt_at = now + timedelta(
                seconds=min(
                    2 ** min(row.attempt, DeliveryDefaults.MAX_BACKOFF_EXPONENT),
                    DeliveryDefaults.MAX_BACKOFF_SECONDS,
                )
            )
            if (
                (uncertain and row.status != DeliveryStatus.RETRY_WAIT)
                or row.attempt >= row.max_attempts
                or now >= row.deadline
            ):
                row.next_attempt_at = DeliveryDefaults.NEVER_AUTO_RETRY
            row.token, row.lease_until = None, None
            if attempt is not None:
                attempt.status, attempt.error_code, attempt.receipt, attempt.ended_at = (
                    row.status,
                    error_code,
                    receipt,
                    now,
                )
            return True
