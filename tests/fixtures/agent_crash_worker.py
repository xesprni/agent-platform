"""仅测试：真实子进程 SDK Worker，在规则草稿副作用完成后等待被 SIGKILL。"""
import asyncio
import json
import sys
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from agent_platform.adapters.agent_runtime.persistence import (
    AgentPersistenceFactory,
    PersistenceOptions,
)
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.modules.agents.worker import AgentWorker


class CrashPointModel(BaseChatModel):
    """仅替换模型传输；规则服务、ORM、SDK graph/checkpoint 和进程都是真实对象。"""

    @property
    def _llm_type(self) -> str:
        return "recovery-process-test"

    def bind_tools(self, tools, **kwargs: Any):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        raise RuntimeError("测试仅使用异步模型路径")

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        if any(isinstance(message, ToolMessage) for message in messages):
            # 第二次模型调用在工具结果 checkpoint 已提交后开始；测试此时真实 kill 子进程。
            await asyncio.sleep(120)
        request = json.loads(next(message.content for message in reversed(messages) if isinstance(message, HumanMessage)))
        message = AIMessage(content="", tool_calls=[{"name": "rules_create_draft", "args": request,
            "id": "crash-recovery-draft"}], usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15})
        return ChatResult(generations=[ChatGeneration(message=message)])


async def main(run_id: str) -> None:
    settings = Settings()
    database = Database(settings)
    runtime = Runtime(database, settings)
    persistence = await AgentPersistenceFactory(PersistenceOptions(database_url=settings.database_url)).open()
    try:
        await AgentWorker(database, settings, runtime, persistence, model_override=CrashPointModel()).execute(run_id)
    finally:
        await runtime.close()
        await persistence.close()
        await database.close()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
