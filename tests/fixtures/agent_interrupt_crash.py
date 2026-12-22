"""仅测试：真实 SDK 连续两次中断，在第二次 checkpoint 提交后、平台 pause 前挂起。"""
import asyncio
import sys
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from sqlalchemy import select

from agent_platform.adapters.agent_runtime.persistence import (
    AgentPersistenceFactory,
    PersistenceOptions,
)
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.modules.agents.models import AgentRun
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.runs.models import Run


class TwoInterruptModel(BaseChatModel):
    """只替换模型传输；两次相同参数工具使用不同调用 ID，真实 MCP 执行由 SDK 驱动。"""

    wire: str

    @property
    def _llm_type(self) -> str:
        return "two-interrupts-test"

    def bind_tools(self, tools, **kwargs: Any):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        count = sum(isinstance(message, ToolMessage) for message in messages)
        calls = [{"name": self.wire, "args": {}, "id": f"distinct-call-{count}"}] if count < 2 else []
        message = AIMessage(content="两次人工确认流程结束" if count >= 2 else "", tool_calls=calls,
            usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15})
        return ChatResult(generations=[ChatGeneration(message=message)])

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        return self._generate(messages)


async def main(run_id: str) -> None:
    settings = Settings()
    database = Database(settings)
    runtime = Runtime(database, settings)
    persistence = await AgentPersistenceFactory(PersistenceOptions(database_url=settings.database_url)).open()
    try:
        async with database.sessions() as session:
            extension = await session.scalar(select(AgentRun).join(Run, Run.id == AgentRun.run_id).where(Run.uid == run_id))
            wire = next(iter(extension.tool_catalog))
        worker = AgentWorker(database, settings, runtime, persistence, model_override=TwoInterruptModel(wire=wire))
        original = worker.conversations.append_event

        async def before_pause(claim, event_type, payload):
            if event_type == "approval.required":
                # astream 已排空、SDK 中断已持久；平台尚未保存新的 pause/清空旧决定。
                print("SECOND_INTERRUPT_CHECKPOINT_COMMITTED", flush=True)
                await asyncio.sleep(120)
            await original(claim, event_type, payload)

        worker.conversations.append_event = before_pause
        await worker.execute(run_id)
    finally:
        await runtime.close()
        await persistence.close()
        await database.close()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
