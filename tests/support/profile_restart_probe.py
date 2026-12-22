"""本机集成测试的只读子进程探针，不是应用入口。

仅从 stdin 接收合成身份与 Profile 标识，重新装配 Settings、ORM 池及配置服务。
不接收 SQL、连接地址或凭据，不调用模型，不修改数据库。
"""

import asyncio
import json
import os
import sys

from sqlalchemy import select
from sqlalchemy.engine import make_url

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor


async def main() -> None:
    """独立加载当前生效快照；输出仅含测试所需的非秘密版本事实。"""
    command = json.loads(sys.stdin.read())
    settings = Settings()
    url = make_url(settings.database_url)
    assert url.drivername == "mysql+asyncmy"
    assert url.host in {"127.0.0.1", "::1"} and url.port == int(os.environ.get("AGENT_PLATFORM_TEST_MYSQL_PORT", "13306")) and not url.query
    database = Database(settings)
    try:
        async with database.sessions() as session:
            identity = await session.scalar(select(Identity).where(Identity.uid == command["actor"]["id"], Identity.tenant_id == command["actor"]["tenant_id"]))
            assert identity is not None
            actor = Actor.model_validate({**command["actor"], "internal_id": identity.id})
            profiles = AgentProfileService(session, settings)
            row = await profiles.get(command["profile_id"], actor)
            assert row.active_revision is not None
            snapshot = await profiles.snapshot(row, row.active_revision, actor)
            print(
                json.dumps(
                    {
                        "pid": os.getpid(),
                        "active_revision": row.active_revision,
                        "revision": row.revision,
                        "snapshot": snapshot,
                    }
                )
            )
    finally:
        await database.close()


if __name__ == "__main__":
    asyncio.run(main())
