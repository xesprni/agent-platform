"""A2A v0.1.0 文本任务适配。协议任务 ID 仅在租户、应用及角色三元作用域内有效。"""

from enum import StrEnum
from typing import Annotated, Final, Literal

from pydantic import BaseModel, Field, StrictInt, StrictStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from agent_platform.bootstrap.database import Database, new_id
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.profile_access import AgentProfileAccess
from agent_platform.modules.applications.access import ApplicationAccessService
from agent_platform.modules.applications.budgets import ApplicationBudgetService
from agent_platform.modules.applications.schemas import ApplicationAccessContext
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.runs.models import TERMINAL_STATUSES, Run, RunStatus
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import check_size, digest
from agent_platform.shared.observability.contracts import MetricsRecorder
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER, JsonObject, StrictModel

from .fleet import result_text
from .models import Bot, Chat
from .repository import Repository, missing
from .runtime import Request, Runtime
from .schemas import Body


class Method(StrEnum):
    """兼容早期任务接口。"""

    SEND = "tasks/send"
    GET = "tasks/get"
    CANCEL = "tasks/cancel"


class Part(BaseModel):
    """只支持文本部分。"""

    type: Literal["text"]
    text: Body


class UserMessage(BaseModel):
    """接入方不能声明自己是助手。"""

    role: Literal["user"]
    parts: list[Part] = Field(min_length=1, max_length=4)


class TaskKey(BaseModel):
    """协议任务编号。"""

    id: str = Field(min_length=1, max_length=120, pattern=r"^[^\x00-\x1f]+$")


class TaskSend(TaskKey):
    """单任务隔离会话，不允许历史会话串用。"""

    message: UserMessage
    sessionId: str | None = Field(default=None, min_length=1, max_length=120)


class Rpc(StrictModel):
    """只接受有响应编号的单次 JSON-RPC 请求。"""

    jsonrpc: Literal["2.0"]
    id: (
        Annotated[StrictStr, Field(min_length=1, max_length=128, pattern=r"^[^\x00-\x1f]+$")]
        | Annotated[StrictInt, Field(ge=-(2**53 - 1), le=2**53 - 1)]
    )
    method: str
    params: JsonObject


class Card(BaseModel):
    """无凭据及内部提示词的发现卡片。"""

    name: str
    description: str
    url: str
    version: str
    capabilities: dict[str, bool]
    skills: list[dict[str, str | list[str]]]
    authentication: dict[str, list[str]]
    defaultInputModes: list[str]
    defaultOutputModes: list[str]


def card(bot: Bot, base: str) -> Card:
    """预览和对外发现使用同一序列化。"""
    return Card(
        name=bot.name,
        description=bot.description,
        url=base.rstrip("/") + "/rpc-api/platform/a2a/bots/" + bot.uid,
        version=str(bot.revision),
        capabilities={
            "streaming": False,
            "pushNotifications": False,
            "stateTransitionHistory": False,
        },
        skills=[{"id": "chat", "name": bot.name, "description": bot.description, "tags": ["text"]}],
        authentication={"schemes": ["Bearer"]},
        defaultInputModes=["text"],
        defaultOutputModes=["text"],
    )


STATES: Final = {
    RunStatus.QUEUED: "submitted",
    RunStatus.RETRY_WAIT: "submitted",
    RunStatus.RUNNING: "working",
    RunStatus.RECOVERY_PENDING: "working",
    RunStatus.WAITING_APPROVAL: "input-required",
    RunStatus.SUCCEEDED: "completed",
    RunStatus.FAILED: "failed",
    RunStatus.TIMED_OUT: "failed",
    RunStatus.CANCELLED: "canceled",
}


class Protocol:
    """复用入口限流和应用认证，锁内重验秘密、应用名单和并发预算。"""

    def __init__(
        self, db: Database, access: ApplicationAccessContext, metrics: MetricsRecorder | None = None
    ):
        self.metrics = metrics
        self.db = db
        self.access = access

    async def _authorize(
        self, session: AsyncSession, uid: str, *, lock: bool = False
    ) -> tuple[Bot, ApplicationAccessContext]:
        query = select(Bot).where(
            Bot.uid == parse_public_uid(uid),
            Bot.tenant_id == self.access.actor.tenant_id,
            Bot.external.is_(True),
            Bot.enabled.is_(True),
            Bot.archived.is_(False),
        )
        if lock:
            # 与工作台保存使用同一主键路径，避免唯一索引与主键锁倒序。
            identifier = await session.scalar(query.with_only_columns(Bot.id))
            bot = (
                await session.get(Bot, identifier, with_for_update=True, populate_existing=True)
                if identifier
                else None
            )
        else:
            bot = await session.scalar(query)
        current = await ApplicationAccessService(session, self.db.settings).current(
            self.access.proof, lock=lock
        )
        current.actor.require(Permission.EXECUTE)
        if (
            not bot
            or bot.archived
            or not bot.enabled
            or not bot.external
            or bot.tenant_id != current.actor.tenant_id
            or current.proof.application_uid not in bot.applications
            or current.application_id != self.access.application_id
        ):
            raise missing()
        return bot, current

    async def discover(self, uid: str, base: str) -> Card:
        """卡片和任务使用相同边界。"""
        async with self.db.sessions() as session:
            bot, access = await self._authorize(session, uid)
            actor = access.actor.model_copy(update={"workflow_runtime_read": True})
            profile = await AgentProfileAccess.require_by_id(
                session, bot.profile_id, actor, execution=True
            )
            if profile.visibility != "tenant":
                raise missing()
            return card(bot, self.db.settings.public_base_url or base)

    async def task(self, uid: str, method: Method, params: TaskKey) -> JsonObject:
        """同键异文或会话冲突不创建新运行。取消和项目运行终态采用同一行锁。"""
        wake = None
        lock = method != Method.GET
        async with self.db.sessions.begin() if lock else self.db.sessions() as session:
            bot, access = await self._authorize(session, uid, lock=lock)
            actor = access.actor.model_copy(update={"workflow_runtime_read": True})
            key = digest([actor.tenant_id, access.application_id, bot.uid, params.id])
            chat_query = select(Chat).where(
                Chat.bot_id == bot.id,
                Chat.application_id == access.application_id,
                Chat.tenant_id == actor.tenant_id,
                Chat.scope_key == key,
            )
            chat = await session.scalar(chat_query.with_for_update() if lock else chat_query)
            if method == Method.SEND and isinstance(params, TaskSend):
                content = "\n".join(part.text for part in params.message.parts)
                signature = digest(params.model_dump(mode="json"))
                if chat and chat.input_digest != signature:
                    raise DomainError("IDEMPOTENCY_CONFLICT", "任务标识已绑定其他输入或会话", 409)
                if not chat:
                    chat = Chat(
                        tenant_id=actor.tenant_id,
                        bot_id=bot.id,
                        application_id=access.application_id,
                        session_key=params.sessionId or new_id(),
                        scope_key=key,
                        input_digest=signature,
                        title="外部任务",
                    )
                    session.add(chat)
                    await session.flush()
                    repo = Repository(session, actor)
                    wake = await Runtime(self.db, repo).accept(
                        bot,
                        chat,
                        Request(key=key, content=content, deadline=access.budgets.deadline_seconds),
                    )
                    if not chat.last_run_id:
                        raise missing()
                    await ApplicationBudgetService.check_capacity(session, access, chat.last_run_id)
                    repo.audit("external.accept", wake, application_id=access.proof.application_uid)
            if not chat or not chat.last_run_id:
                raise missing()
            if method == Method.CANCEL:
                from .repository import lock_engine

                await lock_engine(session, chat, {bot.profile_id})
            run_query = select(Run).where(
                Run.id == chat.last_run_id,
                Run.actor_id == actor.internal_id,
                Run.tenant_id == actor.tenant_id,
            )
            run = await session.scalar(
                run_query.with_for_update()
                if lock
                else run_query.options(load_only(Run.uid, Run.status, Run.result))
            )
            if not run:
                raise missing()
            if method == Method.CANCEL:
                if run.status in TERMINAL_STATUSES and run.status != RunStatus.CANCELLED:
                    raise DomainError("NOT_CANCELABLE", "任务已结束", 409)
                run = await RunService(self.db, self.db.settings, metrics=self.metrics).cancel(
                    run.uid, actor, transaction=session
                )
                Repository(session, actor).audit(
                    "external.cancel", run.uid, application_id=access.proof.application_uid
                )
            response = JSON_OBJECT_ADAPTER.validate_python(
                {
                    "id": params.id,
                    "sessionId": chat.session_key,
                    "status": {"state": STATES[RunStatus(run.status)]},
                    "artifacts": [
                        {"index": 0, "parts": [{"type": "text", "text": result_text(run)}]}
                    ]
                    if run.status == RunStatus.SUCCEEDED
                    else [],
                }
            )
            check_size(response, access.budgets.max_result_bytes)
        if wake:
            self.db.wake_run("AGENT", wake)
        return response
