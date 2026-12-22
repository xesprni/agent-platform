"""本机非空资源表单验收夹具；只登记合成元数据，不连接MCP/Doris或创建凭据。

prepare为既有默认租户管理员创建随机资源及不存在的合成库名；没有凭据，
不得拿此夹具运行查询。cleanup仅停用清单中的自建资源，保留审计与修订。
数据库必须为已授权127.0.0.1:13306，身份只读验证，绝不新建或扩权身份。
"""

import argparse
import asyncio
import json
from pathlib import Path
from uuid import uuid4

from sqlalchemy.engine import make_url

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.models import load_models
from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.models import AgentAsset
from agent_platform.modules.agents.schemas import MCPConnectionCommand, UpdateMCPConnectionCommand
from agent_platform.modules.connections.doris_authorization import DorisAuthorizer
from agent_platform.modules.connections.doris_schemas import DorisGrantCommand
from agent_platform.modules.connections.schemas import CreateConnectionCommand
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.service import IdentityService
from agent_platform.modules.policies.schemas import ConnectionConfig


class FixtureOptions:
    """仅本次已存在的本机验收身份和固定清单，禁止任意目标参数。"""

    ACTOR_ID = "24fee277-c6b7-436e-9a9d-22bf3cc3ddd6"
    PREFIX = "本机界面元数据验收"
    MANIFEST = Path("artifacts/platform-completion/agent-resource-ui-fixture.json")


async def execute(mode: str) -> None:
    """创建或停用有限夹具；操作失败保留已写清单供下次清理。"""
    settings = Settings()
    url = make_url(settings.database_url)
    if url.drivername != "mysql+asyncmy" or url.host != "127.0.0.1" or url.port != 13306:
        raise RuntimeError("此夹具只允许本机13306")
    load_models()
    database = Database(settings)
    try:
        async with database.sessions() as session:
            identity = await session.get(Identity, FixtureOptions.ACTOR_ID)
            if (
                identity is None
                or not identity.enabled
                or identity.tenant_id != "default"
                or identity.kind != "human"
            ):
                raise RuntimeError("既有本机验收身份不可用")
            actor = IdentityService.actor(identity)
            actor.require("connections.manage")
        if mode == "prepare":
            if FixtureOptions.MANIFEST.exists():
                raise RuntimeError("清单已存在，请复用该夹具或先检查清理状态")
            nonce = uuid4().hex[:12]
            manifest: dict[str, str] = {"database": f"ui_only_{nonce}", "state": "preparing"}
            FixtureOptions.MANIFEST.parent.mkdir(parents=True, exist_ok=True)
            FixtureOptions.MANIFEST.write_text(json.dumps(manifest), encoding="utf-8")
            async with database.sessions() as session:
                mcp = await AgentAssetService(session, settings).create_mcp(
                    MCPConnectionCommand(
                        name=f"{FixtureOptions.PREFIX} MCP {nonce}",
                        url="http://127.0.0.1:9/mcp",
                        allowed_tools=["synthetic_echo", "synthetic_summary"],
                    ),
                    actor,
                )
                manifest["mcp_id"] = str(mcp["id"])
                FixtureOptions.MANIFEST.write_text(json.dumps(manifest), encoding="utf-8")
            async with database.sessions() as session:
                connection = await ConnectionService(session, settings).create(
                    CreateConnectionCommand(
                        name=f"{FixtureOptions.PREFIX} Doris {nonce}",
                        kind="doris",
                        config=ConnectionConfig(
                            host="127.0.0.1", port=19030, database=manifest["database"], tls=False
                        ),
                    ),
                    actor,
                )
                manifest["connection_id"] = str(connection["id"])
                FixtureOptions.MANIFEST.write_text(json.dumps(manifest), encoding="utf-8")
            await DorisAuthorizer(database, settings).grant(
                manifest["connection_id"],
                DorisGrantCommand(
                    database=manifest["database"],
                    tables={
                        "synthetic_events": ["event_id", "amount"],
                        "synthetic_totals": ["count"],
                    },
                    source_isolation="tenant_database",
                ),
                actor,
            )
            manifest["state"] = "prepared"
        else:
            manifest = json.loads(FixtureOptions.MANIFEST.read_text(encoding="utf-8"))
            if "mcp_id" in manifest:
                async with database.sessions() as session:
                    asset = await session.get(AgentAsset, manifest["mcp_id"])
                    if (
                        asset is None
                        or asset.tenant_id != actor.tenant_id
                        or not asset.name.startswith(FixtureOptions.PREFIX)
                    ):
                        raise RuntimeError("MCP清单不属于本夹具")
                    await AgentAssetService(session, settings).update_mcp(
                        asset.id,
                        UpdateMCPConnectionCommand(
                            expected_revision=asset.revision,
                            name=asset.name,
                            enabled=False,
                            url="http://127.0.0.1:9/mcp",
                            allowed_tools=["synthetic_echo", "synthetic_summary"],
                        ),
                        actor,
                    )
            if "connection_id" in manifest:
                async with database.sessions() as session:
                    service = ConnectionService(session, settings)
                    connection_row = await service.get(manifest["connection_id"], actor)
                    if not connection_row.name.startswith(FixtureOptions.PREFIX):
                        raise RuntimeError("Doris清单不属于本夹具")
                    await service.set_enabled(connection_row.id, False, actor)
                await DorisAuthorizer(database, settings).grant(
                    manifest["connection_id"],
                    DorisGrantCommand(
                        database=manifest["database"],
                        tables={
                            "synthetic_events": ["event_id", "amount"],
                            "synthetic_totals": ["count"],
                        },
                        source_isolation="tenant_database",
                        enabled=False,
                    ),
                    actor,
                )
            manifest["state"] = "disabled"
        FixtureOptions.MANIFEST.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(json.dumps(manifest, ensure_ascii=False))
    finally:
        await database.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["prepare", "cleanup"])
    asyncio.run(execute(parser.parse_args().mode))
