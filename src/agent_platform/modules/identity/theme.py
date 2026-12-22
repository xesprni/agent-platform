"""按当前人工账号读取、校验和保存管理台的显示偏好。"""

from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only
from sqlalchemy.sql.elements import ColumnElement

from agent_platform.modules.identity.constants import IdentityKind
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor
from agent_platform.shared.contracts import DomainError


class ThemePreferences(BaseModel):
    """主题的完整配置，各项仅接受工作台能够呈现的预设值。"""

    model_config = ConfigDict(extra="forbid", frozen=True)
    mode: Literal["system", "light", "dark"]
    palette: Literal[
        "orange", "graphite", "blue", "green", "violet", "rose", "ocean", "aurora", "sunset"
    ]
    font_size: Literal["small", "standard", "large"]
    layout: Literal["standard", "floating", "wide"]
    density: Literal["compact", "comfortable"]


DEFAULT_THEME: Final = ThemePreferences(
    mode="system", palette="orange", font_size="standard", layout="standard", density="compact"
)


class UserThemeView(BaseModel):
    """已提交的主题快照，修订号为零表示账号从未保存偏好。"""

    revision: int
    preferences: ThemePreferences = Field(
        json_schema_extra={"default": DEFAULT_THEME.model_dump(mode="json")}
    )


class SaveUserTheme(BaseModel):
    """根据最后一次读取的主题修订提交完整配置。"""

    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0, strict=True)
    preferences: ThemePreferences


class UserThemeService:
    """偏好独立修订，修改主题无需提升账号管理修订或让其他设备重新登录。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def _owner(actor: Actor) -> ColumnElement[bool]:
        return (
            (Identity.id == actor.internal_id)
            & (Identity.tenant_id == actor.tenant_id)
            & (Identity.kind == IdentityKind.HUMAN)
            & Identity.enabled.is_(True)
        )

    async def read(self, actor: Actor) -> UserThemeView:
        """只投影本人偏好和修订，旧账号按默认值展示，读取不写库。"""
        row = (
            await self.session.execute(
                select(Identity.theme_preferences, Identity.theme_revision).where(
                    self._owner(actor)
                )
            )
        ).one_or_none()
        if row is None:
            raise DomainError("UNAUTHENTICATED", "请重新登录", 401)
        stored, revision = row
        preferences = DEFAULT_THEME if stored is None else ThemePreferences.model_validate(stored)
        return UserThemeView(preferences=preferences, revision=revision)

    async def save(self, command: SaveUserTheme, actor: Actor) -> UserThemeView:
        """锁定本人账号后核对最新修订并原子提交，过期编辑返回 409。"""
        identity = await self.session.scalar(
            select(Identity)
            .where(self._owner(actor))
            .options(load_only(Identity.theme_revision))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if identity is None:
            raise DomainError("UNAUTHENTICATED", "请重新登录", 401)
        if identity.theme_revision != command.expected_revision:
            raise DomainError("THEME_REVISION_CONFLICT", "主题已在其他位置更新，请重新读取", 409)
        revision = identity.theme_revision + 1
        identity.theme_preferences = command.preferences.model_dump(mode="json")
        identity.theme_revision = revision
        await self.session.commit()
        return UserThemeView(preferences=command.preferences, revision=revision)
