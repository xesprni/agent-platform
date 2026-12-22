"""真实MySQL验证普通运行通过窄授权复用工具，保留回执和默认Agent边界。"""
from dataclasses import dataclass

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from test_agent_history_tools import HistoryGatewayCase, replay_arguments
from test_agent_history_tools import history_gateway_case as history_gateway_case
from test_agent_policy_component_tools import PolicyToolCase, computation_bundle
from test_agent_policy_component_tools import policy_tool_case as policy_tool_case

from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.models import AgentToolReceipt
from agent_platform.modules.agents.tool_contracts import (
    ResourcePermissions,
    ToolBindings,
    ToolConfiguration,
)
from agent_platform.modules.agents.tools.execution_access import tool_configuration
from agent_platform.modules.agents.tools.history import AgentHistoryGateway
from agent_platform.modules.agents.tools.rules import RuleToolGateway
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.schemas import GenericRunCommand, RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


@dataclass
class FixtureToolAccess:
    """仅测试注入端口；真实策略授权由生产策略适配另行验证。"""

    actor: Actor
    config: ToolConfiguration
    revoked: bool = False
    uses_agent_context: bool = False

    def fixed(self, claim: RunClaim) -> ToolConfiguration:
        return self.config.model_copy(deep=True)

    async def authorize(self, session: AsyncSession, claim: RunClaim) -> Actor:
        if self.revoked:
            raise DomainError("IDENTITY_REVOKED", "测试撤权", 403)
        return self.actor

    async def child_accepted(self, session: AsyncSession, claim: RunClaim, child: Run) -> None:
        return None


@dataclass
class RejectChildAccess(FixtureToolAccess):
    """模拟祖先或累计预算拒绝，记录待回滚子运行以核对事务边界。"""

    child_uid: str | None = None

    async def child_accepted(self, session: AsyncSession, claim: RunClaim, child: Run) -> None:
        self.child_uid = child.uid
        raise DomainError("CHILD_LIMIT", "测试子运行限制", 409)


async def test_normal_run_uses_explicit_access_and_never_trusts_business_context(policy_tool_case: PolicyToolCase) -> None:
    case = policy_tool_case
    runs = RunService(case.database, case.settings)
    run = await runs.submit_generic(GenericRunCommand(kind="SIMULATION", request_id=new_id(),
        business_id="tool-projection", scenario="tool-projection", snapshot=computation_bundle(),
        payload={"policy_context": {"policy_id": "forged"}}), case.actor)
    claim = await runs.claim(run.uid, kind="SIMULATION")
    assert claim is not None
    config = ToolConfiguration(tools=ToolBindings(builtin=["rules.create_policy"]),
        permissions=ResourcePermissions(policy_scope="tenant"))
    access = FixtureToolAccess(case.actor, config)
    gateway = RuleToolGateway(case.database, case.settings, case.runtime.policy_runner, access=access)
    arguments = {"name": "普通运行工具", "scenario": new_id()}
    first = await gateway.run("rules.create_policy", arguments, "node:round:call", claim, config)
    assert first == await gateway.run("rules.create_policy", arguments, "node:round:call", claim, config)
    access.revoked = True
    with pytest.raises(DomainError, match="测试撤权"):
        await gateway.run("rules.create_policy", arguments, "node:round:call", claim, config)
    # 默认入口仍要求真实Agent配置/归属，不能因兼容窄投影而接受普通运行。
    with pytest.raises(DomainError):
        await case.gateway().run("rules.create_policy", arguments, "default-call", claim, config)


async def test_simulation_child_rejection_rolls_back_run_and_receipt(policy_tool_case: PolicyToolCase) -> None:
    case = policy_tool_case
    _, change_id = await case.draft()
    runs = RunService(case.database, case.settings)
    parent = await runs.submit_generic(GenericRunCommand(kind="SIMULATION", request_id=new_id(),
        business_id="child-rejection", scenario="child-rejection", snapshot=computation_bundle(),
        payload={"policy_context": {"policy_id": "forged"}}), case.actor)
    claim = await runs.claim(parent.uid, kind="SIMULATION")
    assert claim is not None
    config = tool_configuration(case.config)
    access = RejectChildAccess(case.actor, config)
    gateway = RuleToolGateway(case.database, case.settings, case.runtime.policy_runner, access=access)
    with pytest.raises(DomainError, match="测试子运行限制"):
        await gateway.run("rules.simulate", {"change_id": change_id, "expected_revision": 1,
            "business_id": "child-rejection", "inputs": {}}, "rejected-child", claim, config)
    assert access.child_uid is not None
    async with case.database.sessions() as session:
        assert await session.scalar(select(Run).where(Run.uid == access.child_uid)) is None
        assert await session.scalar(select(AgentToolReceipt).where(
            AgentToolReceipt.run_id == claim.internal_id,
            AgentToolReceipt.tool_call_id == "rejected-child")) is None


async def test_replay_child_rejection_rolls_back_run_and_receipt(history_gateway_case: HistoryGatewayCase) -> None:
    case = history_gateway_case
    runs = RunService(case.database, case.settings)
    parent = await runs.submit_generic(GenericRunCommand(kind="SIMULATION", request_id=new_id(),
        business_id="child-rejection", scenario="child-rejection", snapshot=computation_bundle(),
        payload={"policy_context": {"policy_id": "forged"}}), case.actor)
    claim = await runs.claim(parent.uid, kind="SIMULATION")
    assert claim is not None
    config = tool_configuration(case.config)
    access = RejectChildAccess(case.actor, config)
    gateway = AgentHistoryGateway(case.database, case.settings, access=access)
    with pytest.raises(DomainError, match="测试子运行限制"):
        await gateway.run("history.replay", replay_arguments(case), "rejected-child", claim, config)
    assert access.child_uid is not None
    async with case.database.sessions() as session:
        assert await session.scalar(select(Run).where(Run.uid == access.child_uid)) is None
        assert await session.scalar(select(AgentToolReceipt).where(
            AgentToolReceipt.run_id == claim.internal_id,
            AgentToolReceipt.tool_call_id == "rejected-child")) is None
