"""部署入口：单库结构创建完成后显式执行 python -m agent_platform.bootstrap.initialize。"""

import argparse
import asyncio

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.sdk_schema import SdkSchemaService
from agent_platform.modules.agents.builtin_skills import BuiltinSkillInstaller
from agent_platform.modules.identity.service import IdentityService


async def initialize() -> None:
    """准备 SDK 状态；仅当提供部署密码时创建管理员，否则由显式开放的网页完成设置。"""
    settings = Settings()
    database = Database(settings)
    try:
        await SdkSchemaService(database.engine).initialize()
        if settings.bootstrap_password is not None:
            async with database.sessions() as session:
                await IdentityService(session, settings).bootstrap()
            await BuiltinSkillInstaller(database, settings).install()
    finally:
        await database.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="初始化 SDK 表与部署管理员")
    parser.parse_args()
    asyncio.run(initialize())
