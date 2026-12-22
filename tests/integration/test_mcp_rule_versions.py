"""真实 MCP HTTP 协议的固定历史版本读取，复用原身份与策略范围。"""

import httpx
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from test_external_adapters import adapter_context as adapter_context
from test_external_adapters import mcp_endpoint

from agent_platform.bootstrap.database import new_id
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    PublishCommand,
    RevisionCommand,
)
from agent_platform.modules.changes.service import RuleService

pytestmark = pytest.mark.integration


async def test_mcp_get_historical_version_and_target_validation(adapter_context):
    database, settings, admin, _, key, policy, first_change = adapter_context
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        candidate = await rules.create(
            policy.uid,
            CreateChangeCommand(
                base_version=1,
                bundle={
                    "schema_version": 2,
                    "graph": {
                        "nodes": [
                            {"id": "result", "kind": "output", "bindings": {"new": "request.value"}}
                        ],
                        "edges": [],
                    },
                },
            ),
            admin,
        )
        revision = RevisionCommand(expected_revision=1)
        await rules.check(candidate.uid, revision, admin)
        await rules.submit_review(candidate.uid, revision, admin)
        await rules.approve(candidate.uid, revision, admin)
        await rules.publish(candidate.uid, PublishCommand(idempotency_key=new_id()), admin)
    async with mcp_endpoint(database, settings, allowed_policy_ids=[policy.uid]) as url:
        async with httpx.AsyncClient(headers={"Authorization": "Bearer " + key}) as http:
            async with streamable_http_client(url, http_client=http) as (read, write, _):
                async with ClientSession(read, write) as client:
                    await client.initialize()
                    old = await client.call_tool(
                        "rules.get", {"policy_id": policy.uid, "version": 1}
                    )
                    current = await client.call_tool("rules.get", {"policy_id": policy.uid})
                    assert not old.isError and not current.isError
                    assert old.structuredContent["version"] == 1
                    assert current.structuredContent["version"] == 2
                    assert old.structuredContent["bundle"] != current.structuredContent["bundle"]
                    for arguments in [
                        {"policy_id": policy.uid, "version": 99},
                        {"policy_id": policy.uid, "version": 1, "change_id": first_change},
                        {"policy_id": new_id(), "version": 1},
                    ]:
                        assert (await client.call_tool("rules.get", arguments)).isError
