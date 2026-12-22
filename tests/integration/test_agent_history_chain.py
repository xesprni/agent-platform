"""真实 DeepAgents/MySQL 图从工具返回发现样本；仅模型推理使用脚本替身。"""
import json

import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from runtime_fixtures import extension_by_uid
from sqlalchemy import select
from test_agent_history_tools import HistoryGatewayCase
from test_agent_history_tools import history_gateway_case as history_gateway_case
from test_agent_worker import ScriptedModel

from agent_platform.adapters.agent_runtime.persistence import (
    AgentPersistenceFactory,
    PersistenceOptions,
)
from agent_platform.bootstrap.database import new_id
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import AgentToolReceipt
from agent_platform.modules.agents.schemas import CreateThreadCommand, SendMessageCommand
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.modules.runs.models import Run

pytestmark = pytest.mark.integration


class HistoryChainModel(ScriptedModel):
    """只知道显式策略/窗口；运行 ID 必须从真实历史列表响应发现。"""

    selection: JsonObject
    candidate_id: str
    candidate_digest: str
    discovered_id: str | None = None

    def _reply(self, messages: list[BaseMessage]) -> ChatResult:
        received = {
            item.tool_call_id: json.loads(item.content)
            for item in messages
            if isinstance(item, ToolMessage) and isinstance(item.content, str)
        }
        if "list" not in received:
            action, call_id, arguments = "history_list", "list", self.selection
        elif "trace" not in received:
            items = received["list"]["items"]
            assert len(items) == 1
            self.discovered_id = items[0]["run_id"]
            action, call_id = "history_trace", "trace"
            arguments = {**self.selection, "run_id": self.discovered_id}
        elif "replay" not in received:
            assert received["trace"]["sample"]["run_id"] == self.discovered_id
            assert received["trace"]["trace_available"]
            action, call_id = "history_replay", "replay"
            arguments = {
                **self.selection,
                "run_id": self.discovered_id,
                "candidate_change_id": self.candidate_id,
                "expected_candidate_revision": 1,
                "expected_candidate_digest": self.candidate_digest,
            }
        elif "report" not in received:
            action, call_id = "history_report", "report"
            arguments = {
                **self.selection,
                "replay_run_ids": [received["replay"]["run_id"]],
                "decision_path": ["score"],
            }
        else:
            assert received["report"]["statistics"]["sample_count"] == 1
            assert received["report"]["statistics"]["result_change"]["numerator"] == 1
            assert received["report"]["statistics"]["labels"]["accuracy"] is None
            assert received["replay"]["result"] == {"score": 2}
            assert received["replay"]["source_result"] == {"score": 1}
            return ChatResult(
                generations=[
                    ChatGeneration(
                        message=AIMessage(
                            content="已比较固定候选；没有真实标签，不计算准确率。",
                            usage_metadata={
                                "input_tokens": 10,
                                "output_tokens": 5,
                                "total_tokens": 15,
                            },
                        )
                    )
                ]
            )
        return ChatResult(
            generations=[
                ChatGeneration(
                    message=AIMessage(
                        content="",
                        tool_calls=[{"name": action, "args": arguments, "id": call_id}],
                        usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
                    )
                )
            ]
        )


async def test_real_graph_discovers_history_then_traces_and_replays(
    history_gateway_case: HistoryGatewayCase,
):
    case = history_gateway_case
    runtime = Runtime(case.database, case.settings)
    persistence = await AgentPersistenceFactory(
        PersistenceOptions(database_url=case.settings.database_url)
    ).open()
    try:
        conversations = ConversationService(case.database, case.settings)
        thread = await conversations.create(
            CreateThreadCommand(profile_id=str(case.claim.bundle["profile_id"])), case.actor
        )
        accepted = await conversations.send(
            str(thread["id"]),
            SendMessageCommand(
                content="查询窗口内样本并检查固定候选行为差异", idempotency_key=new_id()
            ),
            case.actor,
        )
        model = HistoryChainModel(
            selection=case.arguments,
            candidate_id=case.candidate_id,
            candidate_digest=case.candidate_digest,
        )
        await AgentWorker(
            case.database, case.settings, runtime, persistence, model_override=model
        ).execute(str(accepted["id"]))
        result = await conversations.get_run(str(accepted["id"]), case.actor)
        assert result["status"] == "SUCCEEDED", json.dumps(result, ensure_ascii=False)
        assert model.discovered_id == case.source_id and result["writer_stopped"]
        assert {"history_list", "history_trace", "history_replay", "history_report"} <= set(
            model.shown_tools
        )
        async with case.database.sessions() as session:
            receipts = (
                await session.scalars(
                    select(AgentToolReceipt).where(AgentToolReceipt.run_id == select(Run.id).where(Run.uid == accepted["id"]).scalar_subquery())
                )
            ).all()
            assert {item.tool_call_id for item in receipts} == {"list", "trace", "replay", "report"}
            extension = await extension_by_uid(session, accepted["id"])
            assert (
                extension is not None and extension.model_calls == 5 and extension.tool_calls == 4
            )
    finally:
        await runtime.close()
        await persistence.close()
