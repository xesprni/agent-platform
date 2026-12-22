"""仅测试：在纠正checkpoint确认前或最终提交前等待真实SIGKILL。"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / 'integration'))
from test_agent_worker import ScriptedModel  # noqa: E402

from agent_platform.adapters.agent_runtime.persistence import (
    AgentPersistenceFactory,
    PersistenceOptions,
)
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.modules.agents.steering import AgentSteeringService
from agent_platform.modules.agents.worker import AgentWorker


async def main(run_id: str, point: str) -> None:
    settings = Settings()
    database = Database(settings)
    runtime = Runtime(database, settings)
    persistence = await AgentPersistenceFactory(PersistenceOptions(database_url=settings.database_url)).open()
    if point == 'before_ack':
        async def wait_ack(self, claim, sequence):
            print('checkpoint-before-ack', flush=True)
            await asyncio.sleep(120)
        AgentSteeringService.acknowledge = wait_ack
    else:
        async def wait_complete(self, claim, result, content, *, steering_sequence=0):
            print('graph-before-complete', flush=True)
            await asyncio.sleep(120)
            return False
        AgentWorker._complete = wait_complete
    try:
        await AgentWorker(database, settings, runtime, persistence,
            model_override=ScriptedModel(action='rules_list' if point == 'before_complete' else '')).execute(run_id)
    finally:
        await runtime.close()
        await persistence.close()
        await database.close()


if __name__ == '__main__':
    asyncio.run(main(sys.argv[1], sys.argv[2]))
