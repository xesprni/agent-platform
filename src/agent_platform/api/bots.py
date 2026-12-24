"""人工工作台入口。协议适配与服务身份入口分开，禁止人工票据进入开放服务。"""

from uuid import UUID

from fastapi import APIRouter, Request

from agent_platform.api.dependencies import ActorDep, DatabaseDep, MetricsDep
from agent_platform.modules.bots.collaboration import Collaboration, Delivery
from agent_platform.modules.bots.fleet import Fleet
from agent_platform.modules.bots.items import Tasks
from agent_platform.modules.bots.protocol import Card, card
from agent_platform.modules.bots.remote import Register, RemoteGateway
from agent_platform.modules.bots.repository import Repository
from agent_platform.modules.bots.schemas import (
    BotInput,
    ChatInput,
    Dispatch,
    History,
    MemoryInput,
    Send,
    Team,
    Transition,
    View,
    Workspace,
)

router = APIRouter(prefix="/admin/platform/bots", tags=["角色团队"])


@router.get("")
async def team(database: DatabaseDep, actor: ActorDep) -> Team:
    """工作台目录。"""
    return await Fleet(database, actor).team()


@router.post("")
async def create(command: BotInput, database: DatabaseDep, actor: ActorDep) -> View:
    """创建角色和唯一主页。"""
    return await Fleet(database, actor).save(command)


@router.put("/{uid}")
async def update(uid: str, command: BotInput, database: DatabaseDep, actor: ActorDep) -> View:
    """更新设置和发布修订。"""
    return await Fleet(database, actor).save(command, uid)


@router.delete("/{uid}", status_code=204)
async def archive(uid: str, revision: int, database: DatabaseDep, actor: ActorDep) -> None:
    """归档角色。"""
    await Fleet(database, actor).archive(uid, revision)


@router.get("/{uid}")
async def workspace(uid: str, database: DatabaseDep, actor: ActorDep) -> Workspace:
    """读取任务、会话和记忆。"""
    return await Fleet(database, actor).workspace(uid)


@router.get("/{uid}/agent.json")
async def preview(uid: str, request: Request, database: DatabaseDep, actor: ActorDep) -> Card:
    """预览卡片不代表已经对外开放。"""
    async with database.sessions() as session:
        return card(
            await Repository(session, actor).bot(uid), database.settings.public_base_url or ""
        )


@router.post("/{uid}/memories")
async def add_memory(
    uid: str, command: MemoryInput, database: DatabaseDep, actor: ActorDep
) -> View:
    """新增记忆。"""
    return await Fleet(database, actor).memory(uid, command)


@router.put("/{uid}/memories/{record}")
async def edit_memory(
    uid: str, record: str, command: MemoryInput, database: DatabaseDep, actor: ActorDep
) -> View:
    """修改记忆。"""
    return await Fleet(database, actor).memory(uid, command, record)


@router.delete("/{uid}/memories/{record}", status_code=204)
async def forget(
    uid: str, record: str, revision: int, database: DatabaseDep, actor: ActorDep
) -> None:
    """遗忘单条记忆。"""
    await Fleet(database, actor).forget(uid, record, revision)


@router.post("/{uid}/chats")
async def chat(uid: str, command: ChatInput, database: DatabaseDep, actor: ActorDep) -> View:
    """新建任务对话。"""
    return await Tasks(database, actor).create(uid, command)


@router.get("/{uid}/chats/{chat_uid}")
async def history(uid: str, chat_uid: str, database: DatabaseDep, actor: ActorDep) -> History:
    """查看运行和协作。"""
    return await Fleet(database, actor).history(uid, chat_uid)


@router.post("/{uid}/chats/{chat_uid}/send")
async def send(
    uid: str, chat_uid: str, command: Send, database: DatabaseDep, actor: ActorDep
) -> View:
    """提交个人消息。"""
    return await Tasks(database, actor).send(uid, chat_uid, command)


@router.post("/{uid}/chats/{chat_uid}/delegate")
async def delegate(
    uid: str, chat_uid: str, command: Dispatch, database: DatabaseDep, actor: ActorDep
) -> View:
    """发起受控交接或提问。"""
    return await Collaboration(database).dispatch(
        Delivery(bot=uid, chat=chat_uid, key=str(command.request_id), message=command), actor
    )


@router.post("/{uid}/items/{item}")
async def change(
    uid: str,
    item: str,
    command: Transition,
    database: DatabaseDep,
    actor: ActorDep,
    metrics: MetricsDep,
) -> View:
    """记录进展或回答确认问题。"""
    return await Tasks(database, actor, metrics).transition(uid, item, command)


@router.post("/{uid}/remotes")
async def register(uid: str, command: Register, database: DatabaseDep, actor: ActorDep) -> View:
    """登记远端卡片。"""
    return await RemoteGateway(database).register(uid, command, actor)


@router.delete("/{uid}/remotes/{remote}", status_code=204)
async def disable(uid: str, remote: UUID, database: DatabaseDep, actor: ActorDep) -> None:
    """关闭远端。"""
    await RemoteGateway(database).disable(uid, remote, actor)
