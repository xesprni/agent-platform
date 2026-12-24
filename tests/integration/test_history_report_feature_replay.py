"""真实特征快照回放后的报告质量：只改规则不应把复用数据误报为未知。"""

from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest
from test_core import core as core
from test_feature_replay import feature_source as feature_source

from agent_platform.bootstrap.database import new_id
from agent_platform.modules.changes.schemas import CreateChangeCommand
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.history.contracts import HistoryAccessScope, HistoryWindow
from agent_platform.modules.history.report_contracts import ReportQuery
from agent_platform.modules.history.report_projection import ReportFactProjection
from agent_platform.modules.runs.replay import ReplayCommand, ReplayService
from agent_platform.modules.runs.simulation import SimulationService, SimulationTarget

pytestmark = pytest.mark.integration


async def test_real_reused_data_and_new_feature_both_keep_known_quality(core, feature_source):
    database, settings, actor = core
    runtime, policy, change, _, requests = feature_source
    start = datetime.now(UTC) - timedelta(seconds=1)
    source = await SimulationService(database, settings, runtime.policy_runner).evaluate(
        SimulationTarget(id=change.uid, policy_id=policy.uid, bundle=change.bundle),
        {},
        actor,
        business_id="validation-business",
    )
    changed = deepcopy(change.bundle)
    changed["rules"]["review.json"]["nodes"][1]["content"]["expressions"][0]["value"] = (
        'amount > 200 ? "REVIEW" : "PASS"'
    )
    async with database.sessions() as session:
        candidate = await RuleService(session, settings).create(
            policy.uid, CreateChangeCommand(bundle=changed), actor
        )
    replay = await ReplayService(database, settings).evaluate(
        ReplayCommand(
            source_run_id=source["run_id"],
            candidate_change_id=candidate.uid,
            idempotency_key=new_id(),
        ),
        actor,
    )
    assert replay["status"] == "SUCCEEDED" and len(requests) == 1
    query = ReportQuery(
        policy_id=policy.uid,
        kind="SIMULATION",
        window=HistoryWindow(start=start, end=datetime.now(UTC) + timedelta(seconds=1)),
        replay_run_ids=[replay["run_id"]],
    )
    async with database.sessions() as session:
        pairs = await ReportFactProjection(session).pairs(
            query, actor, HistoryAccessScope(policy_ids=frozenset({policy.uid}))
        )
    pair = pairs[0]
    assert pair.source.version.bundle_digest != pair.replay.version.bundle_digest
    assert pair.replay.nodes and pair.source.nodes
    assert {node.kind for node in pair.replay.nodes} == {"data", "feature"}
    assert all(node.fields == ("OK",) for node in pair.source.nodes)
    assert all(node.fields == ("OK",) for node in pair.replay.nodes)
