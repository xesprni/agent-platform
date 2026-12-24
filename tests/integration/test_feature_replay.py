"""真实本机 HTTP + MySQL + ZEN 的特征证据与候选回放；只创建随机隔离租户。"""

import asyncio
import json
import os
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select
from sqlalchemy.engine import make_url
from test_core import core as core

from agent_platform.bootstrap.database import new_id
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.modules.changes.schemas import CreateChangeCommand, CreatePolicyCommand
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.connections.schemas import CreateConnectionCommand
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.policies.schemas import ConnectionConfig
from agent_platform.modules.runs.models import Run, RunSnapshot
from agent_platform.modules.runs.replay import ReplayCommand, ReplayService
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.runs.simulation import SimulationService, SimulationTarget
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


@pytest.fixture
async def feature_source(core):
    database, settings, actor = core
    url = make_url(settings.database_url)
    assert url.host == "127.0.0.1" and url.port == make_url(os.environ["AGENT_PLATFORM_TEST_DATABASE_URL"]).port
    now = datetime.now(UTC)
    # 固定合成事件和摄入进度独立于查询参数；请求只能选窗口，不能决定源水位/可用时间。
    events = [now - timedelta(seconds=310)] * 60
    metadata = {"available": now - timedelta(seconds=120), "watermark": now - timedelta(seconds=30)}
    requests = []

    async def respond(reader, writer):
        try:
            header = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 2)
            target = header.split(b" ")[1].decode()
            query = parse_qs(urlsplit(target).query)
            start, end = (datetime.fromisoformat(query[key][0]) for key in ("start", "end"))
            requests.append((start, end))
            selected = [event for event in events if start <= event < end]
            body = json.dumps(
                {
                    "count": len(selected),
                    "event": max(selected, default=end).isoformat(),
                    "available": metadata["available"].isoformat(),
                    "watermark": metadata["watermark"].isoformat(),
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                }
            ).encode()
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                + str(len(body)).encode()
                + b"\r\nConnection: close\r\n\r\n"
                + body
            )
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(respond, "127.0.0.1", 0)
    runtime = Runtime(database, settings)
    try:
        async with database.sessions() as session:
            connections = ConnectionService(session, settings)
            row = await connections.create(
                CreateConnectionCommand(
                    name="feature-local-synthetic",
                    kind="http",
                    config=ConnectionConfig(
                        base_url=f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
                    ),
                ),
                actor,
            )
            snapshot = await connections.snapshot(row["id"], 1, actor)
            raw = json.loads(
                await asyncio.to_thread(Path("tests/fixtures/feature_bundle_v2.json").read_text)
            )
            raw["connections"]["source"] = snapshot.model_dump(mode="json")
            rules = RuleService(session, settings)
            policy = await rules.create_policy(
                CreatePolicyCommand(name="特征证据隔离测试", scenario=new_id()), actor
            )
            change = await rules.create(policy.uid, CreateChangeCommand(bundle=raw), actor)
        yield runtime, policy, change, metadata, requests
    finally:
        await runtime.close()
        server.close()
        await server.wait_closed()


async def test_real_candidate_replay_reuses_original_feature_identity_without_fetch(
    core, feature_source
):
    database, settings, actor = core
    runtime, policy, change, _, requests = feature_source
    simulation = await SimulationService(database, settings, runtime.policy_runner).evaluate(
        SimulationTarget(id=change.uid, policy_id=policy.uid, bundle=change.bundle),
        {},
        actor,
        business_id="validation-business",
    )
    assert simulation["result"] == {"decision": "REVIEW"}
    assert len(requests) == 1
    async with database.sessions() as session:
        original = await session.scalar(
            select(RunSnapshot.payload).where(
                RunSnapshot.run_id.in_(select(Run.id).where(Run.uid == simulation["run_id"]))
            )
        )
        changed = deepcopy(change.bundle)
        changed["rules"]["review.json"]["nodes"][1]["content"]["expressions"][0]["value"] = (
            'amount > 200 ? "REVIEW" : "PASS"'
        )
        candidate = await RuleService(session, settings).create(
            policy.uid, CreateChangeCommand(bundle=changed), actor
        )
    report = await ReplayService(database, settings).evaluate(
        ReplayCommand(
            source_run_id=simulation["run_id"],
            candidate_change_id=candidate.uid,
            idempotency_key=new_id(),
        ),
        actor,
    )
    assert report["status"] == "SUCCEEDED", report["error"]
    assert report["result"] == {"decision": "PASS"} and len(requests) == 1
    replay = await RunService(database, settings).get(report["run_id"], actor)
    assert replay.bundle_digest != simulation["bundle_digest"]
    async with database.sessions() as session:
        copied = await session.scalar(
            select(RunSnapshot.payload).where(RunSnapshot.run_id == replay.id)
        )
        assert copied == original
        assert (
            copied["field_evidence"]["count"]["definition_ref"]["bundle_digest"]
            == simulation["bundle_digest"]
        )
        changed["operations"]["lookup"]["features"]["count"]["window"]["duration_seconds"] += 1
        changed["graph"]["nodes"][1]["config"]["features"]["amount"]["window"][
            "duration_seconds"
        ] += 1
        unsupported = await RuleService(session, settings).create(
            policy.uid, CreateChangeCommand(bundle=changed), actor
        )
    missing = await ReplayService(database, settings).evaluate(
        ReplayCommand(
            source_run_id=simulation["run_id"],
            candidate_change_id=unsupported.uid,
            idempotency_key=new_id(),
        ),
        actor,
    )
    assert missing["status"] == "FAILED" and missing["error"]["code"] == "SNAPSHOT_MISSING"
    assert len(requests) == 1


async def test_late_source_value_is_failed_and_persisted_in_real_store(core, feature_source):
    database, settings, actor = core
    runtime, policy, change, metadata, requests = feature_source
    metadata["available"] = datetime.now(UTC) + timedelta(hours=1)
    with pytest.raises(DomainError) as failed:
        await SimulationService(database, settings, runtime.policy_runner).evaluate(
            SimulationTarget(id=change.uid, policy_id=policy.uid, bundle=change.bundle),
            {},
            actor,
            business_id="validation-business",
        )
    assert failed.value.code == "FEATURE_NOT_YET_AVAILABLE" and len(requests) == 1
    from agent_platform.modules.runs.models import Run

    async with database.sessions() as session:
        run = await session.scalar(select(Run).where(Run.tenant_id == actor.tenant_id))
        assert run.status == "FAILED" and run.result is None
        evidence = await session.scalar(
            select(RunSnapshot.payload).where(RunSnapshot.run_id == run.id)
        )
        assert evidence["field_evidence"]["count"]["status"] == "STALE"
        assert evidence["value"]["count"] == 60
