"""角色工作台输入契约。身份、调用链和会话归属由服务端独立解析。"""

import re
import unicodedata
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Final, Literal, Self
from urllib.parse import unquote, urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from agent_platform.shared.schemas import StrictModel


class Limits:
    """平台强制上限，模型不能调整。"""

    HOPS: Final = 4
    MESSAGES: Final = 10
    REQUEST_REPLY: Final = 2
    MEMORY_BYTES: Final = 8192
    PAGE: Final = 100
    HISTORY: Final = 40
    TEXT: Final = 8000
    HOME: Final = "home"
    TOOL: Final = "bot_decide"
    DELEGATE: Final = "bot_delegate"
    REMOTE: Final = "bot_remote"
    SNAPSHOT: Final = "bot_context"
    EVENTS: Final = 20
    RETRIES: Final = 4
    BACKOFF_SECONDS: Final = 5
    PAGES: Final = 3
    SECRET: Final = re.compile(
        r"(?:api[ _-]?key|token|password|passwd|secret|credential|pwd|密钥|秘钥|口令|密码|令牌)"
        r"""["']?(?: ?[=:：是为] ?| )\S+"""
        r"|(?:bearer|basic) \S+|(?:sk[-_]|bza_|gh[pousr]_|github_pat_|xox[baprs]-|AKIA|AIza|bzk_)[\w.-]{6,}"
        r"|-----BEGIN (?:[A-Z0-9-]+ ){0,4}PRIVATE KEY|eyJ[\w-]+\.[\w-]+\.[\w-]+|://[^\s/:@]+:[^\s/@]+@",
        re.I,
    )
    OPAQUE: Final = re.compile(r"[A-Za-z0-9_+/=-]{32,}")
    IDENTIFIER: Final = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)


class State(StrEnum):
    """任务的权威状态。"""

    PLANNED = "planned"
    ACTIVE = "in_progress"
    WAIT = "waiting"
    NEEDS = "needs_you"
    DONE = "done"
    CANCELED = "canceled"


class Kind(StrEnum):
    """答复只能由受信的完成处理器产生。"""

    HANDOFF = "handoff"
    QUESTION = "question"
    REPLY = "reply"


type Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
type Body = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=Limits.TEXT)
]


class BotInput(StrictModel):
    """完整替换设置，编辑须提交原修订。"""

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    description: Body
    soul_prompt: Body
    avatar: str = Field(default="协", min_length=1, max_length=6)
    color: Literal["primary", "success", "info", "warning"] = "primary"
    enabled: bool = True
    agent_uid: UUID
    agent_revision: int = Field(ge=1)
    partners: list[UUID] = Field(default_factory=list, max_length=24)
    external: bool = False
    applications: list[UUID] = Field(default_factory=list, max_length=24)
    revision: int = Field(default=0, ge=0)


def contains_secret(value: str) -> bool:
    """规范化全角和零宽变体，拦截常见凭据及疑似高风险长串。"""
    clean = "".join(
        ch for ch in unicodedata.normalize("NFKC", value) if unicodedata.category(ch) != "Cf"
    )
    clean = re.sub(r"\s+", " ", clean.strip())
    if Limits.SECRET.search(clean):
        return True
    # 普通链接的域名和路径可能很长。查询与片段仍可能携带未命名或编码过的凭据。
    for word in clean.split():
        if word.lower().startswith(("https://", "http://")):
            try:
                url = urlsplit(word)
            except ValueError:
                return True
            if url.hostname and url.username is None:
                word = unquote(url.query + " " + url.fragment)
                if Limits.SECRET.search(word):
                    return True
        if any(not Limits.IDENTIFIER.fullmatch(m.group()) for m in Limits.OPAQUE.finditer(word)):
            return True
    return False


def memory_record(topic: str, content: str) -> str:
    """写入和注入共用字节口径。转义尖括号，正文不能伪造记忆起止标记。"""
    from agent_platform.shared.json import canonical_json

    return canonical_json([topic, content]).replace("<", r"\u003c").replace(">", r"\u003e")


class MemoryInput(StrictModel):
    """对所有可写字段执行相同秘密检测，正文不进入拒绝日志。"""

    topic: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    source: Title = "手动记录"
    active: bool = True
    revision: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def no_secrets(self) -> Self:
        """拒绝常见凭据及高风险长串，包含全角和零宽变体。"""
        if len(memory_record(self.topic, self.content).encode()) > Limits.MEMORY_BYTES:
            raise ValueError("单条记忆超过注入字节上限")
        for value in (self.content, self.topic, self.source):
            if contains_secret(value):
                raise ValueError("记忆不能包含疑似凭据")
        return self


class ChatInput(StrictModel):
    """任务对话可单独创建或附带完成标准。"""

    title: Title
    done_means: Body | None = None


class Send(StrictModel):
    """请求键在同一逻辑会话内唯一。"""

    content: Body
    request_id: UUID


class Delegate(StrictModel):
    """仅支持向前派发，回报不通过自由输入构造。"""

    target: UUID
    kind: Literal["handoff", "question"]
    content: Body


class Dispatch(Delegate):
    """浏览器生成幂等键，工具入口从运行及调用标识推导。"""

    request_id: UUID


class Question(StrictModel):
    """关键决策所需上下文与可选短答案。"""

    question: Title
    context: Body
    choices: list[Title] = Field(default_factory=list, max_length=6)


class Transition(StrictModel):
    """所有状态变更使用所见修订，待确认只能回答或取消。"""

    revision: int = Field(ge=1)
    state: State
    note: str = Field(default="", max_length=2000)
    prompt: Question | None = None


class View(BaseModel):
    """只投影公开字段。"""

    model_config = ConfigDict(from_attributes=True)
    uid: str


class ProfileView(BotInput):
    """工作台角色和待办总数。"""

    uid: str
    needs: int
    restricted: bool = False


class AgentChoice(View):
    """选择具体已发布版本。"""

    name: str
    revision: int


class Named(View):
    """可见伙伴或应用标识。"""

    name: str


class Team(BaseModel):
    """角色目录与已授权的可选依赖。"""

    bots: list[ProfileView]
    agents: list[AgentChoice]
    applications: list[Named]
    admin: bool
    bots_truncated: bool = False
    agents_truncated: bool = False
    applications_truncated: bool = False


class MemoryView(MemoryInput):
    """人工维护的记录时间。"""

    uid: str
    created_at: datetime


class ChatView(View):
    """逻辑会话身份跨版本稳定。"""

    title: str
    home: bool
    thread_uid: str | None


class ItemView(View):
    """待确认卡与进度。"""

    title: str
    chat_uid: str
    state: State
    revision: int
    done_means: str
    context: str
    question: str
    choices: list[str]
    events: list[str]
    events_truncated: bool = False


class Workspace(BaseModel):
    """详情只包含个人会话，外部应用任务不可混入。"""

    chats: list[ChatView]
    items: list[ItemView]
    memories: list[MemoryView]
    remotes: list[Named]
    chats_truncated: bool = False
    items_truncated: bool = False
    memories_truncated: bool = False
    remotes_truncated: bool = False


class TurnView(View):
    """运行真实状态与消息。"""

    agent_uid: str
    status: str
    content: str
    output: str
    attempt: int
    thread_uid: str
    created_at: datetime


class MessageView(View):
    """有向消息与同链回报。"""

    source: str
    target: str
    kind: Kind
    pending: bool
    content: str
    correlation_id: str
    hop_depth: int


class History(BaseModel):
    """会话内按时间顺序展示运行和协作。"""

    turns: list[TurnView]
    messages: list[MessageView]
    messages_truncated: bool = False
    turns_truncated: bool = False
    chat: ChatView
