"""只读历史查询服务；复用 Run ORM，统一租户/策略/种类/时间边界。"""

import base64
import binascii
from datetime import datetime

from pydantic import Field, ValidationError
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Load, load_only
from sqlalchemy.sql.elements import ColumnElement

from agent_platform.bootstrap.database import aware
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.changes.models import Change
from agent_platform.modules.history.contracts import (
    HistoryAccessScope,
    HistoryLimits,
    HistoryListQuery,
    HistoryPage,
    HistorySample,
    HistorySelection,
    HistoryTrace,
    HistoryTraceQuery,
)
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.policies.schemas import StrictModel
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError, InputRejectedError
from agent_platform.shared.json import check_size, digest


class _Cursor(StrictModel):
    """仅用于分页编码的内部位置；查询摘要绑定种类、窗口和策略。"""

    selection_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    created_at: datetime
    run_id: str = Field(min_length=1, max_length=36)


class HistoryQueryService:
    """调用方提供短生命周期 Session；不提交事务，也不在事务内取外部数据。

    基础服务检查 actor 能力与显式可信范围。实时身份/Profile、父运行 fencing
    属于入口网关职责；此服务没有独立对外端点，也不能直接挂到模型工具。
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def condition(
        query: HistorySelection, actor: Actor, scope: HistoryAccessScope
    ) -> ColumnElement[bool]:
        """构造可信范围内的ORM查询条件，先验证权限、策略和窗口。"""
        actor.require(Permission.READ)
        actor.require(Permission.DATA_READ)
        if query.policy_id not in scope.policy_ids:
            raise DomainError("HISTORY_SCOPE_DENIED", "策略不在当前历史授权范围", 403)
        if scope.window is not None and (
            query.window.start < scope.window.start or query.window.end > scope.window.end
        ):
            raise DomainError("HISTORY_SCOPE_DENIED", "查询窗口超出可信触发窗口", 403)
        return and_(
            RunService.visible_condition(actor),
            Run.policy_id == select(Policy.id).where(Policy.uid == parse_public_uid(query.policy_id), Policy.tenant_id == actor.tenant_id).scalar_subquery(),
            Run.kind == query.kind,
            Run.created_at >= query.window.start.replace(tzinfo=None),
            Run.created_at < query.window.end.replace(tzinfo=None),
        )

    @staticmethod
    def _sample(row: Run, policy_uid: str, candidate_uid: str | None) -> HistorySample:
        """只投影列级查询允许的摘要字段；不触发延迟加载。"""
        return HistorySample.model_validate(
            {
                "run_id": row.uid,
                "business_id": row.business_id,
                "policy_id": policy_uid,
                "kind": row.kind,
                "status": row.status,
                "policy_version": row.policy_version,
                "candidate_change_id": candidate_uid,
                "candidate_revision": row.candidate_revision,
                "bundle_digest": row.bundle_digest,
                "created_at": aware(row.created_at),
                "completed_at": aware(row.completed_at) if row.completed_at else None,
            }
        )

    @staticmethod
    def _projection() -> Load:
        """raiseload 阻止未来维护时悄悄引入逐行查询或读取大 JSON。"""
        return Load(Run).load_only(
            Run.id,
            Run.uid,
            Run.business_id,
            Run.policy_id,
            Run.kind,
            Run.status,
            Run.policy_version,
            Run.candidate_change_id,
            Run.candidate_revision,
            Run.bundle_digest,
            Run.created_at,
            Run.completed_at,
            raiseload=True,
        )

    async def list(
        self, query: HistoryListQuery, actor: Actor, scope: HistoryAccessScope
    ) -> HistoryPage:
        """有界读取 limit+1 条，不 COUNT 全表；游标改变范围时拒绝复用。"""
        condition = self.condition(query, actor, scope)
        selection = HistorySelection(
            policy_id=query.policy_id, window=query.window, kind=query.kind
        )
        selection_digest = digest(selection.model_dump(mode="json"))
        if query.cursor is not None:
            cursor = self._decode_cursor(query.cursor, selection_digest)
            cursor_id = await self.session.scalar(select(Run.id).where(Run.uid == parse_public_uid(cursor.run_id), condition))
            if cursor_id is None:
                raise InputRejectedError("HISTORY_CURSOR_INVALID", "历史分页游标不在请求范围")
            position = cursor.created_at.replace(tzinfo=None)
            condition = and_(
                condition,
                or_(
                    Run.created_at > position,
                    and_(Run.created_at == position, Run.id > cursor_id),
                ),
            )
        rows = (
            await self.session.execute(
                select(Run, Change.uid).outerjoin(Change, Change.id == Run.candidate_change_id)
                .options(self._projection())
                .where(condition)
                .order_by(Run.created_at, Run.id)
                .limit(query.limit + 1)
            )
        ).all()
        items = [self._sample(row, query.policy_id, candidate_uid) for row, candidate_uid in rows[: query.limit]]
        has_more = len(rows) > query.limit
        next_cursor = None
        if has_more:
            last = items[-1]
            cursor = _Cursor(
                selection_digest=selection_digest, created_at=last.created_at, run_id=last.run_id
            )
            next_cursor = base64.urlsafe_b64encode(cursor.model_dump_json().encode()).decode()
        return HistoryPage(
            selection=selection, items=items, next_cursor=next_cursor, has_more=has_more
        )

    @staticmethod
    def _decode_cursor(value: str, selection_digest: str) -> _Cursor:
        try:
            raw = base64.b64decode(value.encode("ascii"), altchars=b"-_", validate=True)
            cursor = _Cursor.model_validate_json(raw)
            if cursor.created_at.tzinfo is None or cursor.selection_digest != selection_digest:
                raise ValueError("游标不匹配")
            cursor.created_at = aware(cursor.created_at)
            return cursor
        except (ValueError, UnicodeError, binascii.Error, ValidationError) as error:
            raise InputRejectedError("HISTORY_CURSOR_INVALID", "历史分页游标无效或范围已改变") from error

    async def sample(
        self, query: HistoryTraceQuery, actor: Actor, scope: HistoryAccessScope
    ) -> HistorySample:
        """回放只需验证固定样本身份，避免为授权读取整份 trace。"""
        row = (await self.session.execute(
            select(Run, Change.uid).outerjoin(Change, Change.id == Run.candidate_change_id)
            .options(self._projection())
            .where(self.condition(query, actor, scope), Run.uid == parse_public_uid(query.run_id))
        )).first()
        if row is None:
            raise DomainError("HISTORY_SAMPLE_NOT_FOUND", "历史样本不存在或不在请求范围", 404)
        return self._sample(row[0], query.policy_id, row[1])

    @classmethod
    def require_selection(
        cls, query: HistorySelection, actor: Actor, scope: HistoryAccessScope
    ) -> None:
        """缓存返回仍验证当前能力与可信范围；不把缓存当作授权凭证。"""
        cls.condition(query, actor, scope)

    async def trace(
        self, query: HistoryTraceQuery, actor: Actor, scope: HistoryAccessScope
    ) -> HistoryTrace:
        """只读授权范围内证据；过大 trace 明确拒绝，不静默裁剪为完整结果。"""
        condition = self.condition(query, actor, scope)
        row = (await self.session.execute(
            select(Run, Change.uid).outerjoin(Change, Change.id == Run.candidate_change_id)
            .options(self._projection(), load_only(Run.trace, Run.error))
            .where(condition, Run.uid == parse_public_uid(query.run_id))
        )).first()
        if row is None:
            raise DomainError("HISTORY_SAMPLE_NOT_FOUND", "历史样本不存在或不在请求范围", 404)
        run, candidate_uid = row
        check_size(run.trace, HistoryLimits.MAX_TRACE_BYTES)
        return HistoryTrace(
            sample=self._sample(run, query.policy_id, candidate_uid),
            trace=run.trace,
            trace_available=run.trace is not None,
            trace_truncated=bool(run.error and run.error.get("trace_truncated") is True),
        )
