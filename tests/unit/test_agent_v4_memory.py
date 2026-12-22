"""v4 经验投影完整、来源隔离和有界分页；真实 Store 在集成层另验。"""

import json
from datetime import UTC, datetime, timedelta

from langgraph.store.memory import InMemoryStore

from agent_platform.adapters.agent_runtime.memory import ScopedAgentMemory
from agent_platform.modules.agents.schemas import CreateAgentCommand
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.shared.contracts import ExecutionContext


def claim(config, *, run="run-a", thread="thread-a"):
    now = datetime.now(UTC)
    return RunClaim(internal_id=1,
        run_id=run,
        attempt=1,
        context=ExecutionContext(
            tenant_id="tenant",
            actor_id="actor",
            run_id=run,
            deadline=now + timedelta(seconds=60),
            as_of_time=now,
            attempt_token="token",
        ),
        bundle={
            "profile_id": "profile",
            "profile_revision": 2,
            "config": config.model_dump(mode="json"),
        },
        inputs={
            "input": "说明",
            "structured_input": {"amount": 123, "currency": "CNY"},
            "thread_id": thread,
        },
        bundle_digest="digest",
    )


async def test_v4_json_input_sources_and_legacy_namespace_do_not_mix():
    store = InMemoryStore()
    config = CreateAgentCommand(name="v4").config
    config.memory.cross_thread = True
    writer = ScopedAgentMemory(store, claim(config), config)
    await writer.remember("有真实来源的摘要")
    reader = ScopedAgentMemory(store, claim(config, run="run-b", thread="thread-b"), config)
    values = json.loads(await reader.read())
    entry = values["entries"][0]
    assert '"amount":123' in entry["input"] and "说明" in entry["input"]
    assert entry["profile_revision"] == 2 and entry["run_id"] == "run-a"
    assert entry["config_digest"] and not entry["input_truncated"]
    legacy_store = InMemoryStore()
    await legacy_store.aput(("agent_memory", "tenant", "profile", "actor"), "old-run",
        {"input": "旧格式正文不能进入新经验视图", "response": "旧结果"})
    latest_reader = ScopedAgentMemory(legacy_store, claim(config, run="new", thread="new"), config)
    assert await latest_reader.read() == ""
    await store.aput(
        ("agent_memory", "tenant", "profile", "actor"),
        "old-entry",
        {
            "input": "旧记录",
            "thread_id": "old",
            "expires_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
        },
    )
    assert "旧记录" not in await reader.read()
    assert await writer.read() == ""


async def test_v4_scans_past_expired_same_thread_and_never_splits_json():
    store = InMemoryStore()
    config = CreateAgentCommand(name="v4").config
    config.memory.cross_thread = True
    writer = ScopedAgentMemory(store, claim(config), config)
    for index in range(20):
        current = ScopedAgentMemory(
            store, claim(config, run=f"run-{index}", thread=f"thread-{index}"), config
        )
        await current.remember("长摘要" * 2000)
    for index in range(10):
        await store.aput(
            writer.namespace,
            f"invalid-{index}",
            {"thread_id": "thread-a", "expires_at": "2000-01-01T00:00:00+00:00"},
        )
    encoded = await writer.read()
    payload = json.loads(encoded)
    assert 0 < len(payload["entries"]) <= writer.MAX_ENTRIES
    assert len(encoded.encode()) <= writer.MAX_TEXT_BYTES
    assert payload["budget_truncated"]
    assert all(item["response_truncated"] for item in payload["entries"])
    assert not payload["scan_truncated"]


async def test_v4_missing_sources_are_ignored_and_scan_cap_reported():
    store = InMemoryStore()
    config = CreateAgentCommand(name="v4").config
    config.memory.cross_thread = True
    memory = ScopedAgentMemory(store, claim(config), config)
    for index in range(51):
        await store.aput(
            memory.namespace,
            str(index),
            {
                "thread_id": "other",
                "expires_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
            },
        )
    assert json.loads(await memory.read()) == {
        "entries": [],
        "scan_truncated": True,
        "budget_truncated": False,
    }
