"""全目录错误契约闸门：真实Factory/网关输入边界与ORM，不发送外部请求。

独立审计清单及强制人工中断门禁位于test_agent_tool_registry_contract单元测试。
本文件只验证真实Factory与ORM边界；全目录参数拒绝不等同所有业务分支覆盖。
具体业务拒绝、SDK继续推理和外部执行未知仍由各工具族的真实链路测试验证。
"""

import json

import pytest
from agent_run_fixtures import accepted_agent_run
from langchain.tools import ToolRuntime
from langchain_core.tools import StructuredTool
from sqlalchemy import func, select
from test_agent_policy_component_tools import policy_tool_case as policy_tool_case

from agent_platform.adapters.agent_runtime.tool_errors import RecoverableToolErrors
from agent_platform.modules.agents.models import AgentToolReceipt
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    ListResourceScope,
    ResourcePermissions,
    ScopedToolOptions,
    SkillResourceScope,
)
from agent_platform.modules.agents.tools.factory import AgentToolFactory
from agent_platform.modules.agents.tools.registry import BuiltinToolRegistry
from agent_platform.modules.connections.doris_schemas import DatabaseExecutionBinding
from agent_platform.modules.connections.schemas import CreateConnectionCommand
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.policies.schemas import ConnectionConfig
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import InputRejectedError

pytestmark = pytest.mark.integration


async def test_all_factories_reject_invalid_input_without_tool_receipts(policy_tool_case) -> None:
    """实际装配并调用全部注册工具的参数边界；无模型、外部SQL或HTTP派发。

    合成租户、Profile、线程、Run与工具网关均真实。直接调用coroutine只检验
    输入适配，不执行SDK图，也不声称验证了人工批准后副作用或全部业务错误。
    """
    case = policy_tool_case
    async with case.database.sessions() as session:
        connection = await ConnectionService(session, case.settings).create(
            CreateConnectionCommand(
                name="仅用于输入契约，不派发", kind="sql", config=ConnectionConfig(host="127.0.0.1", port=1)
            ), case.actor,
        )
    connection_id = str(connection["id"])
    config = AgentConfig(
        tools=ScopedToolOptions(
            builtin=sorted(BuiltinToolRegistry.names()),
            database_connections=[DatabaseExecutionBinding(
                binding_protocol_version=1, access_mode="database_account", connection_id=connection_id, revision=1,
            )],
        ),
        permissions=ResourcePermissions(
            policy_scope="tenant", list_scope=ListResourceScope(mode="tenant"),
            skill_scope=SkillResourceScope(mode="tenant"), connection_ids=[connection_id],
        ),
    )
    parent = await accepted_agent_run(
        (case.database, case.settings, case.actor), config, scenario="tool-error-contract"
    )
    claim = await RunService(case.database, case.settings).claim(parent.uid, kind="AGENT")
    assert claim is not None
    factory = AgentToolFactory(case.database, case.settings, case.runtime, claim)
    assembled = {tool.name: tool for tool in await factory.build()}
    checked: set[str] = set()
    for descriptor in BuiltinToolRegistry.entries():
        tool = assembled[descriptor.wire_name]
        assert isinstance(tool, StructuredTool)
        call_id = f"invalid-{descriptor.wire_name}"
        runtime = ToolRuntime(
            state={}, context=None, config={}, stream_writer=lambda value: None,
            tool_call_id=call_id, store=None,
        )
        assert tool.coroutine is not None
        with pytest.raises(InputRejectedError) as rejected:
            await tool.coroutine(runtime=runtime, unexpected_contract_field=True)
        message = RecoverableToolErrors.message(
            rejected.value, name=descriptor.wire_name, tool_call_id=call_id
        )
        assert message is not None, descriptor.name
        assert message.tool_call_id == call_id and message.status == "error", descriptor.name
        error = json.loads(str(message.content))["error"]
        assert error["recoverable"] is True and error["next_action"], descriptor.name
        checked.add(descriptor.name)
    assert checked == BuiltinToolRegistry.names()
    async with case.database.sessions() as session:
        receipts = await session.scalar(select(func.count()).select_from(AgentToolReceipt).where(
            AgentToolReceipt.run_id == claim.internal_id
        ))
    assert receipts == 0
