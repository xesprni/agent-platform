"""管理维护用例显式使用管理员，不改变共享普通业务账号的默认能力。"""

import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.modules.identity.schemas import Actor


@pytest.fixture
async def maintenance_core(
    core: tuple[Database, Settings, Actor],
) -> tuple[Database, Settings, Actor]:
    """复用本例租户/资源，只为受控维护建立独立、真实的管理员身份。"""
    database, settings, actor = core
    operator = await persisted_actor(
        database,
        ActorFixtureOptions(
            tenant_id=actor.tenant_id,
            username="maintenance-admin",
            is_admin=True,
        ),
    )
    return database, settings, operator
