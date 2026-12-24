"""角色与逻辑会话长期存在。运行、应用及消息均用数字父键纳入平台引用守卫。"""

from datetime import datetime
from typing import Final

from sqlalchemy import JSON, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from agent_platform.bootstrap.database import Base, new_id, utcnow
from agent_platform.bootstrap.identifiers import PublicUUID, internal_id_type

BOT_TABLES: Final = (
    "bot_profile",
    "bot_memory",
    "bot_chat",
    "bot_turn",
    "bot_item",
    "bot_item_event",
    "bot_chain",
    "bot_a2a_message",
    "external_a2a_agent",
)


def options(description: str) -> dict[str, str]:
    """双引擎的列类型投影与平台现有模型共用。"""
    return dict(
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_bin",
        comment=description,
    )


class Record:
    """稳定公开身份与内部键分离。"""

    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部行键"
    )
    uid: Mapped[str] = mapped_column(PublicUUID(), unique=True, default=new_id, comment="公开编号")
    tenant_id: Mapped[str] = mapped_column(String(64), comment="可信租户")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="记录时间 UTC"
    )


class Bot(Record, Base):
    """成员私有角色。只有管理员能显式开放给指定应用。"""

    __tablename__ = "bot_profile"
    __table_args__ = (
        Index("ix_bot_owner", "owner_id", "tenant_id", "archived"),
        options("角色配置"),
    )
    owner_id: Mapped[int] = mapped_column(
        internal_id_type(), info={"reference": "identity.id"}, comment="拥有者"
    )
    profile_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "agent_profile.id"},
        comment="已发布智能体",
    )
    agent_revision: Mapped[int] = mapped_column(comment="固定发布修订")
    revision: Mapped[int] = mapped_column(default=1, comment="配置修订")
    name: Mapped[str] = mapped_column(String(80), comment="名称")
    description: Mapped[str] = mapped_column(Text, comment="职责")
    soul_prompt: Mapped[str] = mapped_column(Text, comment="角色指令")
    avatar: Mapped[str] = mapped_column(String(12), comment="头像")
    color: Mapped[str] = mapped_column(String(20), comment="标识颜色")
    enabled: Mapped[bool] = mapped_column(comment="启用")
    archived: Mapped[bool] = mapped_column(default=False, comment="已归档")
    partners: Mapped[list[str]] = mapped_column(JSON, comment="允许协作的角色编号")
    external: Mapped[bool] = mapped_column(comment="开放接入")
    applications: Mapped[list[str]] = mapped_column(JSON, comment="允许接入的应用编号")


class Owned(Record):
    """由角色拥有的资源。"""

    bot_id: Mapped[int] = mapped_column(
        internal_id_type(), info={"reference": "bot_profile.id"}, comment="所属角色"
    )


class Memory(Owned, Base):
    """由用户维护的长期事实。"""

    __tablename__ = "bot_memory"
    __table_args__ = (Index("ix_bot_memory_bot_id", "bot_id"), options("角色记忆"))
    topic: Mapped[str] = mapped_column(String(60), comment="主题")
    content: Mapped[str] = mapped_column(Text, comment="事实")
    source: Mapped[str] = mapped_column(String(120), comment="来源")
    active: Mapped[bool] = mapped_column(comment="有效")
    revision: Mapped[int] = mapped_column(default=1, comment="编辑修订")


class Chat(Owned, Base):
    """每个角色固定一个主页。外部任务按应用与请求标识隔离。"""

    __tablename__ = "bot_chat"
    __table_args__ = (UniqueConstraint("bot_id", "scope_key"), options("角色会话"))
    scope_key: Mapped[str] = mapped_column(String(64), comment="主页键或会话作用域摘要")
    title: Mapped[str] = mapped_column(String(120), comment="标题")
    application_id: Mapped[int | None] = mapped_column(
        internal_id_type(), index=True, info={"reference": "application.id"}, comment="外部应用"
    )
    session_key: Mapped[str | None] = mapped_column(String(120), comment="协议会话标识")
    input_digest: Mapped[str | None] = mapped_column(String(64), comment="外部任务原始请求摘要")
    thread_id: Mapped[int | None] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "agent_thread.id"},
        comment="当前引擎会话",
    )
    last_run_id: Mapped[int | None] = mapped_column(
        internal_id_type(), index=True, info={"reference": "run.id"}, comment="最近运行"
    )


class Item(Owned, Base):
    """任务状态与最后一个待决问题绑定同一修订。"""

    __tablename__ = "bot_item"
    __table_args__ = (
        Index("ix_bot_item_state", "bot_id", "state"),
        Index("ix_bot_item_state_id", "state", "id"),
        options("任务项"),
    )
    chat_id: Mapped[int] = mapped_column(
        internal_id_type(), index=True, info={"reference": "bot_chat.id"}, comment="所属会话"
    )
    title: Mapped[str] = mapped_column(String(120), comment="任务")
    done_means: Mapped[str] = mapped_column(Text, comment="完成标准")
    state: Mapped[str] = mapped_column(String(20), comment="当前状态")
    revision: Mapped[int] = mapped_column(default=1, comment="状态修订")
    question: Mapped[str] = mapped_column(Text, default="", comment="待确认问题")
    context: Mapped[str] = mapped_column(Text, default="", comment="决策背景")
    choices: Mapped[list[str]] = mapped_column(JSON, default=list, comment="快捷答案")
    run_id: Mapped[int | None] = mapped_column(
        internal_id_type(), index=True, info={"reference": "run.id"}, comment="绑定的当前运行"
    )
    attempt: Mapped[int | None] = mapped_column(comment="等待中的运行批次")


class ItemEvent(Record, Base):
    """决策与进度只追加。"""

    __tablename__ = "bot_item_event"
    __table_args__ = options("任务时间线")
    item_id: Mapped[int] = mapped_column(
        internal_id_type(), index=True, info={"reference": "bot_item.id"}, comment="任务"
    )
    actor_id: Mapped[int] = mapped_column(
        internal_id_type(), index=True, info={"reference": "identity.id"}, comment="执行身份"
    )
    state: Mapped[str] = mapped_column(String(20), comment="事件状态")
    note: Mapped[str] = mapped_column(Text, comment="备注或决策")


class Chain(Record, Base):
    """锁住本行后分配消息预算，预留回报槽位。"""

    __tablename__ = "bot_chain"
    __table_args__ = options("协作链")
    used: Mapped[int] = mapped_column(default=0, comment="已分配消息数")


class Turn(Record, Base):
    """每轮固定调用链和真实运行，换引擎不覆盖历史。"""

    __tablename__ = "bot_turn"
    __table_args__ = (
        Index("ix_bot_turn_chat_id_id", "chat_id", "id"),
        UniqueConstraint("chat_id", "request_key"),
        options("角色运行关联"),
    )
    chat_id: Mapped[int] = mapped_column(
        internal_id_type(), info={"reference": "bot_chat.id"}, comment="会话"
    )
    run_id: Mapped[int] = mapped_column(
        internal_id_type(), unique=True, info={"reference": "run.id"}, comment="运行"
    )
    chain_id: Mapped[int] = mapped_column(
        internal_id_type(), index=True, info={"reference": "bot_chain.id"}, comment="调用链"
    )
    path: Mapped[list[str]] = mapped_column(JSON, comment="有向角色路径")
    request_key: Mapped[str] = mapped_column(String(64), comment="本轮请求摘要")
    input_digest: Mapped[str] = mapped_column(String(64), comment="内容摘要")


class Message(Record, Base):
    """委派和回报共享链。唯一父引用保证每个委派只回报一次。"""

    __tablename__ = "bot_a2a_message"
    __table_args__ = (
        UniqueConstraint("source_chat_id", "request_key"),
        Index("ix_bot_pending", "pending", "id"),
        options("协作消息"),
    )
    source_chat_id: Mapped[int] = mapped_column(
        internal_id_type(), info={"reference": "bot_chat.id"}, comment="发起会话"
    )
    target_chat_id: Mapped[int] = mapped_column(
        internal_id_type(), index=True, info={"reference": "bot_chat.id"}, comment="目标会话"
    )
    chain_id: Mapped[int] = mapped_column(
        internal_id_type(), index=True, info={"reference": "bot_chain.id"}, comment="调用链"
    )
    parent_id: Mapped[int | None] = mapped_column(
        internal_id_type(),
        unique=True,
        info={"reference": "bot_a2a_message.id"},
        comment="被答复的原消息",
    )
    request_key: Mapped[str] = mapped_column(String(64), comment="消息幂等摘要")
    path: Mapped[list[str]] = mapped_column(JSON, comment="调用路径")
    hop_depth: Mapped[int] = mapped_column(comment="调用深度")
    kind: Mapped[str] = mapped_column(String(20), comment="通信类型")
    content: Mapped[str] = mapped_column(Text, comment="协作正文")
    failures: Mapped[int] = mapped_column(default=0, comment="回报连续失败次数")
    retry_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), comment="回报下次尝试时间 UTC"
    )
    pending: Mapped[bool] = mapped_column(comment="等待回报")


class Remote(Owned, Base):
    """管理员限定某个角色可访问的外部端点。"""

    __tablename__ = "external_a2a_agent"
    __table_args__ = (Index("ix_external_a2a_agent_bot_id", "bot_id"), options("远端角色"))
    name: Mapped[str] = mapped_column(String(80), comment="远端名称")
    card_url: Mapped[str] = mapped_column(Text, comment="卡片地址")
    endpoint: Mapped[str] = mapped_column(Text, comment="固定同源端点")
    encrypted_token: Mapped[str] = mapped_column(Text, comment="加密凭据")
    enabled: Mapped[bool] = mapped_column(default=True, comment="可调用")
