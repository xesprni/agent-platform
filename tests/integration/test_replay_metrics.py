"""回放API与Worker均观测固定证据执行；原始SQL真实调用一次，回放不重新取数。"""

import httpx
import pytest
from test_core import core as core
from test_run_workloads import workload_environment as workload_environment

from agent_platform.api.app import create_app
from agent_platform.api.dependencies import get_actor
from agent_platform.bootstrap.database import new_id
from agent_platform.entrypoints.worker.execution import WorkerExecutor
from agent_platform.modules.runs.schemas import GenericRunCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.runs.simulation import SimulationService
from agent_platform.shared.observability.contracts import MetricName

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("background", [False, True], ids=["api", "worker"])
async def test_replay_lifecycle_and_nodes_use_actual_runtime_recorder(
    workload_environment, background
):
    database, settings, actor, runtime, observed, bundle = workload_environment
    runs = RunService(database, settings)
    source = await runs.submit_generic(
        GenericRunCommand(
            business_id="validation-business",
            kind="SIMULATION",
            request_id=new_id(),
            scenario="metric-replay-source",
            snapshot=bundle,
            payload={"amount": 17},
        ),
        actor,
    )
    await SimulationService(database, settings, runtime.policy_runner).execute(source.uid, actor)
    if background:
        run = await runs.submit_generic(
            GenericRunCommand(
                business_id="validation-business",
                kind="REPLAY",
                request_id=new_id(),
                scenario="metric-replay-worker",
                snapshot=bundle,
                payload={"source_run_id": source.uid},
            ),
            actor,
        )
        await WorkerExecutor(database, settings, runtime).execute(run.uid, "REPLAY")
        await WorkerExecutor(database, settings, runtime).execute(run.uid, "REPLAY")
        final = await runs.get(run.uid, actor)
        assert final.status == "SUCCEEDED" and final.result == {"amount": 17}
        snapshot = runtime.metrics.snapshot()
    else:
        app = create_app(settings)

        async def identity():
            return actor

        app.dependency_overrides[get_actor] = identity
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                command = {"source_run_id": source.uid, "idempotency_key": new_id()}
                response = await client.post("/admin/riskcenter/replays", json=command)
                assert response.status_code == 200
                assert response.json()["status"] == "SUCCEEDED" and response.json()["result"] == {
                    "amount": 17
                }
                assert (await client.post("/admin/riskcenter/replays", json=command)).status_code == 200
            snapshot = app.state.runtime.metrics.snapshot()
    nodes = [entry for entry in snapshot.series if entry.name == MetricName.NODE_QUALITY]
    assert sum(entry.total for entry in nodes) == 2
    for name in [
        MetricName.RUN_FIRST_QUEUE_SECONDS,
        MetricName.RUN_READY_WAIT_SECONDS,
        MetricName.RUN_TERMINALS,
        MetricName.RUN_END_TO_END_SECONDS,
    ]:
        entries = [entry for entry in snapshot.series if entry.name == name]
        assert len(entries) == 1 and entries[0].count == 1 and entries[0].labels[0] == "REPLAY"
    assert len(observed.workloads) == 1
    assert sum(pool.source_calls for pool in runtime.pools.snapshots()) == 1
    assert snapshot.diagnostics.rejected == 0
