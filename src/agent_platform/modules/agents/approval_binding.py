"""人工决定固定到确切 SDK 中断；旧批准不得授权新的外部副作用。"""
from collections.abc import Sequence

from langgraph.types import Interrupt

from agent_platform.adapters.agent_runtime.event_payloads import EventPayloadSnapshot
from agent_platform.modules.agents.grafana_mcp import GrafanaMCP
from agent_platform.modules.agents.schemas import AgentApprovalAction, PendingAgentApproval
from agent_platform.modules.agents.tools.registry import BuiltinToolRegistry
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.json import digest
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


def interrupt_payload(interruptions: Sequence[Interrupt]) -> JsonObject:
    """保留展示值，并绑定 ID 与完整 action/review 配置摘要；仅从真实 SDK 状态构造。"""
    values = [JSON_OBJECT_ADAPTER.validate_python(item.value) for item in interruptions]
    return JSON_OBJECT_ADAPTER.validate_python({"interrupts": values,
        "interrupt_bindings": {item.id: digest(value) for item, value in zip(interruptions, values, strict=True)}})


def pending_approval(
    attempt: int, payload: JsonObject | None, tool_catalog: JsonObject | None,
) -> PendingAgentApproval:
    """按 SDK 顺序展示本次暂停的全部动作；历史载荷无法完整解析时保留批次并省略明细。"""
    approval = PendingAgentApproval(attempt=attempt, actions=[])
    interrupts = (payload or {}).get("interrupts")
    if not isinstance(interrupts, list):
        return approval
    descriptions = {tool.wire_name: tool.description for tool in BuiltinToolRegistry.entries()}
    descriptions.update(GrafanaMCP.DESCRIPTIONS)
    actions: list[AgentApprovalAction] = []
    for interrupt in interrupts:
        requests = interrupt.get("action_requests") if isinstance(interrupt, dict) else None
        if not isinstance(requests, list):
            return approval
        for request in requests:
            if not isinstance(request, dict) or not isinstance(name := request.get("name"), str):
                return approval
            args = request.get("args")
            if not isinstance(args, dict):
                return approval
            preview = EventPayloadSnapshot.capture(args)
            projected = preview["data"]
            description = descriptions.get(name)
            remote = (tool_catalog or {}).get(name)
            if description is None and isinstance(remote, dict) and isinstance(remote.get("name"), str):
                description = f"调用 MCP 工具 {remote['name']}"
            actions.append(AgentApprovalAction(
                name=name, description=description,
                args=projected if isinstance(projected, dict) else {"预览": projected},
                args_truncated=preview["truncated"] is True,
            ))
    return PendingAgentApproval(attempt=attempt, actions=actions)


def decision_matches(resume: JsonObject, checkpoint_id: object, interruptions: Sequence[Interrupt]) -> bool:
    """必须集合及摘要全部相等；checkpoint_id 为含 generation 的 SDK thread key；旧记录、空中断一律不授权。"""
    return bool(interruptions) and isinstance(checkpoint_id, str) and (
        resume.get("checkpoint_id") == checkpoint_id
        and resume.get("interrupt_bindings") == interrupt_payload(interruptions)["interrupt_bindings"]
        and resume.get("decision") in {"approve", "reject"}
    )
