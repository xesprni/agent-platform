"""MCP 有界目录与单一截止点；真实传输由 integration 验证。"""

import asyncio

import pytest
from mcp.types import ListToolsResult, Tool

from agent_platform.adapters.agent_runtime.mcp import MCPDeadline, MCPRemoteClient
from agent_platform.shared.contracts import DomainError


class DirectoryClient:
    """按明确页返回协议对象，不伪造真实网络证据。"""

    def __init__(self, pages):
        self.pages = iter(pages)
        self.cursors = []

    async def list_tools(self, cursor=None):
        self.cursors.append(cursor)
        return next(self.pages)


def tool(name="echo", **schema):
    return Tool(name=name, inputSchema={"type": "object", **schema})


async def test_pages_collected_without_truncating_registered_tools():
    client = DirectoryClient(
        [
            ListToolsResult(tools=[tool("hidden")], nextCursor="second"),
            ListToolsResult(tools=[tool()]),
        ]
    )
    result = await MCPRemoteClient._bounded_directory(client, frozenset({"echo"}))
    assert [item["name"] for item in result] == ["echo"] and client.cursors == [None, "second"]


@pytest.mark.parametrize(
    "pages, code",
    [
        (
            [
                ListToolsResult(tools=[tool()], nextCursor="loop"),
                ListToolsResult(tools=[], nextCursor="loop"),
            ],
            "MCP_CATALOG_LIMIT",
        ),
        ([ListToolsResult(tools=[tool(), tool()])], "MCP_CATALOG_LIMIT"),
        ([ListToolsResult(tools=[tool(str(index)) for index in range(101)])], "MCP_CATALOG_LIMIT"),
        (
            [ListToolsResult(tools=[tool(**{"$ref": "https://not-called.invalid/schema"})])],
            "INVALID_AGENT_SCHEMA",
        ),
        ([ListToolsResult(tools=[])], "MCP_CATALOG_CHANGED"),
    ],
)
async def test_unsafe_or_incomplete_directory_rejected(pages, code):
    with pytest.raises(DomainError) as error:
        await MCPRemoteClient._bounded_directory(DirectoryClient(pages), frozenset({"echo"}))
    assert error.value.code == code


async def test_deadline_cannot_restart_on_second_session():
    deadline = MCPDeadline.after(0.01)
    assert deadline.remaining() <= 0.01
    await asyncio.sleep(0.02)
    with pytest.raises(DomainError, match="总期限"):
        deadline.remaining()
