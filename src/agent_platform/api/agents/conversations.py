"""会话 API 与可续传 SSE；浏览器断开不取消已经接受的执行。"""
import asyncio
import json
from collections.abc import Sequence
from contextlib import nullcontext
from datetime import UTC
from typing import Annotated

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import load_only

from agent_platform.adapters.agent_runtime.notifications import AgentWakeup
from agent_platform.api.common.pagination import Limit, Offset
from agent_platform.api.dependencies import (
    ActorDep,
    DatabaseDep,
    MetricsDep,
    SessionDep,
    SettingsDep,
)
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.event_history import (
    AgentEventHistory,
    AgentEventPage,
    AgentEventPageQuery,
)
from agent_platform.modules.agents.management_schemas import AgentUsageLimits, AgentUsageQuery
from agent_platform.modules.agents.message_contracts import AgentMessagePage, AgentMessagePageQuery
from agent_platform.modules.agents.models import AgentEvent, AgentProfile, AgentRun, AgentThread
from agent_platform.modules.agents.profile_access import AgentProfileAccess
from agent_platform.modules.agents.purge import PurgeState
from agent_platform.modules.agents.schemas import (
    AdoptProfileRevisionCommand,
    AgentRunDetail,
    CreateThreadCommand,
    ResumeAgentCommand,
    SendMessageCommand,
    ThreadListQuery,
)
from agent_platform.modules.agents.steering import AgentSteeringService
from agent_platform.modules.agents.steering_contracts import (
    SteerAgentCommand,
    SteeringMessagePage,
    SteeringMessageView,
)
from agent_platform.modules.agents.usage import AgentUsageService
from agent_platform.modules.agents.usage_contracts import AgentUsageView
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.identity.service import IdentityService
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.modules.runs.models import TERMINAL_STATUSES, Run, RunStatus
from agent_platform.shared.contracts import DomainError

router = APIRouter(prefix="/admin/riskcenter", tags=["Agent 会话"])


@router.get("/agent-threads")
async def threads(database: DatabaseDep, settings: SettingsDep, actor: ActorDep, offset: Offset = 0, limit: Limit = 30, profile_id: str | None = None,
                  policy_id: str | None = None, change_id: str | None = None, thread_id: str | None = None) -> JsonObject:
    query = ThreadListQuery(offset=offset, limit=limit, profile_id=profile_id, thread_id=thread_id, policy_id=policy_id, change_id=change_id)
    return await ConversationService(database, settings).list(query, actor)


@router.post("/agent-threads", status_code=201)
async def create_thread(command: CreateThreadCommand, database: DatabaseDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    return await ConversationService(database, settings).create(command, actor)


@router.post("/agent-threads/{thread_id}/profile-revision")
async def adopt_profile_revision(thread_id: str, command: AdoptProfileRevisionCommand, database: DatabaseDep,
                                 settings: SettingsDep, actor: ActorDep) -> JsonObject:
    """显式切换已发布配置，不能影响仍在等待/执行的运行。"""
    return await ConversationService(database, settings).adopt_profile_revision(thread_id, command, actor)


@router.get("/agent-threads/{thread_id}/messages")
async def messages(thread_id: str, database: DatabaseDep, settings: SettingsDep, actor: ActorDep, offset: Offset = 0, limit: Limit = 100) -> JsonObject:
    return await ConversationService(database, settings).messages(thread_id, actor, offset, limit)


@router.post("/agent-threads/{thread_id}/messages", status_code=202)
async def send(thread_id: str, command: SendMessageCommand, database: DatabaseDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    return await ConversationService(database, settings).send(thread_id, command, actor)


@router.get("/agent-threads/{thread_id}/messages/page")
async def message_page(thread_id: str, query: Annotated[AgentMessagePageQuery, Query()],
                       database: DatabaseDep, settings: SettingsDep, actor: ActorDep) -> AgentMessagePage:
    """读取最新消息页或按当前会话消息UUID翻页；不影响已接受运行与原offset接口。"""
    return await ConversationService(database, settings).message_page(thread_id, query, actor)


@router.get("/agent-runs/{run_id}", response_model=AgentRunDetail, response_model_exclude_unset=True)
async def run_detail(run_id: str, database: DatabaseDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    return await ConversationService(database, settings).get_run(run_id, actor)


@router.post("/agent-runs/{run_id}/steering", status_code=202)
async def steer(run_id: str, command: SteerAgentCommand, database: DatabaseDep, actor: ActorDep) -> SteeringMessageView:
    """受理普通用户纠正，当前工具结束后在下一模型边界加入上下文。"""
    return await AgentSteeringService(database).accept(run_id, command, actor)


@router.get("/agent-runs/{run_id}/steering")
async def steering_messages(run_id: str, database: DatabaseDep, actor: ActorDep) -> SteeringMessagePage:
    """恢复有界纠正状态，读历史不会重新发送指令。"""
    return await AgentSteeringService(database).read(run_id, actor)


@router.post("/agent-runs/{run_id}/cancel")
async def cancel(run_id: str, database: DatabaseDep, settings: SettingsDep, actor: ActorDep, metrics: MetricsDep) -> JsonObject:
    return await ConversationService(database, settings, metrics=metrics).cancel(run_id, actor)


@router.post("/agent-runs/{run_id}/resume")
async def resume(run_id: str, command: ResumeAgentCommand, database: DatabaseDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    return await ConversationService(database, settings).resume(run_id, command, actor)


@router.get("/agent-runs/{run_id}/events/page")
async def event_page(run_id: str, query: Annotated[AgentEventPageQuery, Query()],
                     session: SessionDep, actor: ActorDep) -> AgentEventPage:
    """读取本人历史运行的调用证据或公开回复分片，游标按运行内序号前进。"""
    return await AgentEventHistory(session).page(run_id, query, actor)


@router.get("/agent-runs/{run_id}/events")
async def events(run_id: str, request: Request, database: DatabaseDep, settings: SettingsDep, actor: ActorDep,
                 session: SessionDep, last_event_id: Annotated[str | None, Header()] = None) -> StreamingResponse:
    """事件序号绑定当前 run，实时复验账号；流式等待期间不占用数据库连接。"""
    actor.require(Permission.READ)
    visible = (
        select(Run, AgentThread.uid, AgentRun.profile_revision, AgentRun.writer_stopped,
               AgentRun.event_sequence)
        .options(load_only(Run.uid, Run.status, Run.result, Run.error, Run.attempt, Run.pause_payload))
        .join(AgentRun, AgentRun.run_id == Run.id)
        .join(AgentThread, AgentThread.id == AgentRun.thread_id)
        .join(AgentProfile, AgentProfile.id == AgentThread.profile_id)
        .where(
            Run.uid == parse_public_uid(run_id), Run.tenant_id == actor.tenant_id,
            AgentThread.purge_state == PurgeState.ACTIVE, AgentThread.tenant_id == actor.tenant_id,
            AgentThread.actor_id == actor.internal_id, AgentProfileAccess.visible_condition(actor),
        )
    )
    internal_id = await session.scalar(visible.with_only_columns(Run.id))
    if internal_id is None:
        raise DomainError("RUN_NOT_FOUND", "Agent 运行不存在", 404)
    await session.rollback()
    cursor = 0
    if last_event_id:
        try:
            parts = last_event_id.split(":")
            if len(parts) not in {2, 4} or (len(parts) == 4 and parts[2] != "status"):
                raise ValueError
            owner, sequence = parts[:2]
            if owner != run_id or int(sequence) < 0:
                raise ValueError
            cursor = int(sequence)
        except ValueError as error:
            raise DomainError("INVALID_EVENT_CURSOR", "事件游标不属于此运行") from error

    async def stream():
        sequence = cursor
        token = request.headers.get("authorization", "").removeprefix("Bearer ").removeprefix("bearer ")
        delay = settings.agent_poll_min_seconds
        loop = asyncio.get_running_loop()
        keepalive_at = loop.time() + settings.agent_stream_recheck_seconds
        notifications = getattr(getattr(request.app.state, "runtime", None), "notifications", None)
        subscription = (notifications.subscribe(run_id) if notifications is not None
                        else nullcontext(AgentWakeup(None)))
        async with subscription as wakeup:
            while not await request.is_disconnected():
                async with database.sessions() as db_session:
                    state = (await db_session.execute(visible)).one_or_none()
                    if state is None:
                        return
                    row, thread_uid, revision, stopped, last_sequence = state
                    finished = row.status in {
                        *TERMINAL_STATUSES, RunStatus.WAITING_APPROVAL, RunStatus.RECOVERY_PENDING
                    }
                    due = loop.time() >= keepalive_at
                    # 空闲期间仍检查所有权和可见性。每个有正文的批次均需实时核验令牌。
                    if due or finished or last_sequence > sequence:
                        try:
                            current = await IdentityService(db_session, settings).authenticate(token)
                            current.require(Permission.READ)
                        except DomainError:
                            return
                        if current.id != actor.id or current.tenant_id != actor.tenant_id:
                            return
                    rows: Sequence[AgentEvent] = []
                    if last_sequence > sequence:
                        rows = (await db_session.scalars(
                            select(AgentEvent).where(
                                AgentEvent.run_id == internal_id, AgentEvent.sequence > sequence,
                                AgentEvent.sequence <= last_sequence,
                            ).order_by(AgentEvent.sequence).limit(100)
                        )).all()
                # 所有 yield 和 Redis 等待都在会话外，慢客户端不会占用 MySQL 连接。
                for event in rows:
                    sequence = event.sequence
                    payload = {"id": f"{run_id}:{sequence}", "sequence": sequence, "type": event.type,
                               "payload": event.payload, "created_at": event.created_at.replace(tzinfo=UTC).isoformat()}
                    yield f"id: {run_id}:{sequence}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                if len(rows) == 100:
                    continue
                if finished:
                    detail = {"id": row.uid, "run_id": row.uid, "thread_id": thread_uid,
                              "status": row.status, "profile_revision": revision, "writer_stopped": stopped,
                              "result": row.result, "error": row.error}
                    payload = {"id": f"{run_id}:{sequence}:status:{row.status}", "sequence": sequence,
                               "type": "run.status", "payload": detail}
                    yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                    return
                if due:
                    yield ": keepalive\n\n"
                    keepalive_at = loop.time() + settings.agent_stream_recheck_seconds
                if rows:
                    delay = settings.agent_poll_min_seconds
                notified = await wakeup.wait(min(delay, max(0, keepalive_at - loop.time())))
                delay = (settings.agent_poll_min_seconds if notified
                         else min(settings.agent_poll_max_seconds, delay * 2))

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/agent-runs/{run_id}/usage")
async def run_usage(
    run_id: str, session: SessionDep, actor: ActorDep,
    offset: Offset = 0, limit: Limit = AgentUsageLimits.ATTEMPT_PAGE_SIZE,
) -> AgentUsageView:
    """全账本摘要加有界明细页，未知供应商usage不视为0。"""
    return await AgentUsageService(session).read(
        run_id, actor, query=AgentUsageQuery(offset=offset, limit=limit)
    )
