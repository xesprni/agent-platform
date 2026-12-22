"""显式有界回收部署租户的过期会话元数据，不删除审计或恢复旧凭据。"""

import argparse
import asyncio

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.modules.identity.session_maintenance import (
    SessionMaintenanceService,
    SessionRetentionQuery,
)


async def cleanup(retention_seconds: int) -> int:
    """保留期限为部署者显式参数，每次最多100个已失效会话。"""
    settings = Settings()
    query = SessionRetentionQuery(
        tenant_id=settings.bootstrap_tenant_id, retention_seconds=retention_seconds
    )
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            return await SessionMaintenanceService(session).purge(query)
    finally:
        await database.close()


def main() -> None:
    """受控运维入口不输出身份、令牌、摘要或连接配置。"""
    parser = argparse.ArgumentParser(description="有界回收已失效认证元数据；需显式选择保留秒数")
    parser.add_argument("--retention-seconds", type=int, required=True)
    args = parser.parse_args()
    count = asyncio.run(cleanup(args.retention_seconds))
    print(f"已回收{count}个过期会话；每批最多100个，审计保留。")


if __name__ == "__main__":
    main()
