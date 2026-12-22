"""LLM 配置、协议和纯回放覆盖边界；不访问模型、数据库或 MCP。"""

import ipaddress
import json

import httpx
import pytest
from pydantic import ValidationError

from agent_platform.adapters.policy_llm.model import HttpModelTransport
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.llm.contracts import PolicyLlmConfig
from agent_platform.modules.policies.llm.eligibility import PolicyToolEligibility
from agent_platform.modules.policies.llm.validation import draft_llm_selection, render_template
from agent_platform.modules.runs.llm_journal import DbLlmJournal
from agent_platform.modules.runs.replay_coverage import replay_coverage
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest


@pytest.fixture(autouse=True)
def _stable_model_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep transport tests deterministic while exercising DNS policy."""
    monkeypatch.setattr(
        "agent_platform.shared.network.socket.getaddrinfo",
        lambda *args, **kwargs: [(2, 1, 6, "", ("93.184.216.34", args[1]))],
    )


def bundle():
    model = {"provider": "openai-compatible", "base_url": "https://model.invalid/v1", "model_ids": ["test"], "capabilities": {"structured_output": True}}
    return {"schema_version": 2, "model_bindings": {"model": {"asset_id": "00000000-0000-0000-0000-000000000001", "revision": 1, "digest": digest(model), "config": model}},
        "graph": {"nodes": [{"id": "llm", "kind": "llm", "config": {"llm": {"model_ref": "model", "model_id": "test"}}}, {"id": "out", "kind": "output", "bindings": {"text": "nodes.llm.text"}}], "edges": [{"source": "llm", "target": "out"}]}}


def test_old_sparse_snapshot_and_digest_are_unchanged():
    raw = {"schema_version": 2, "graph": {"nodes": [{"id": "out", "kind": "output"}], "edges": []}}
    plan = PolicyCompiler().compile_snapshot(raw)
    assert plan.snapshot == raw and plan.bundle_digest == digest(raw)
    assert "model_bindings" not in plan.bundle.model_dump(mode="json")
    assert "llm" not in plan.bundle.graph.nodes[0].config.model_dump(mode="json")
    assert replay_coverage(raw, []).required == 0


@pytest.mark.parametrize("name", ["rules.publish", "rules.rollback", "rules.delete_policy", "mcp.fake"])
def test_approval_and_unknown_tools_rejected_at_compile_and_draft(name):
    raw = bundle()
    raw["graph"]["nodes"][0]["config"]["llm"]["tools"] = {"builtin": [name]}
    for operation in (PolicyCompiler().compile_snapshot, draft_llm_selection):
        with pytest.raises(DomainError) as failure:
            operation(raw)
        assert failure.value.code in {"LLM_TOOL_APPROVAL_REQUIRED", "LLM_TOOL_UNKNOWN"}


def test_side_effect_alone_does_not_exclude_database_execute():
    assert PolicyToolEligibility.require("database.execute").side_effect is True
    assert PolicyToolEligibility.require("rules.create_policy").side_effect is True


@pytest.mark.parametrize("template", ["{input.x}", "{input[0]}", "{input!r}", "{input:>10}", "{missing}", "{"])
def test_template_cannot_traverse_or_evaluate(template):
    with pytest.raises(DomainError):
        render_template(template, {"message": "hello"})


def test_template_only_expands_local_variables_once():
    assert render_template("{{raw}} {message} {score}", {"message": "{input}", "score": 3}) == "{raw} {input} 3"


@pytest.mark.parametrize("change", [{"model_ref": "missing"}, {"model_id": "unregistered"}, {"skills": ["missing"]}, {"output_mode": "json_schema"}])
def test_missing_model_skill_and_json_schema_fail_compile(change):
    raw = bundle()
    raw["graph"]["nodes"][0]["config"]["llm"].update(change)
    with pytest.raises(DomainError):
        PolicyCompiler().compile_snapshot(raw)


@pytest.mark.parametrize("config", [{"max_model_calls": 0}, {"max_tool_calls": 129}, {"max_tokens": 1}, {"temperature": 3}, {"tools": {"mcp_connections": []}}])
def test_invalid_budget_and_mcp_configuration_rejected(config):
    with pytest.raises(ValidationError):
        PolicyLlmConfig.model_validate(config)


def test_missing_usage_keeps_reserved_budget_across_recovery():
    records = {"llm:node:model:0:pending": {"kind": "model", "tokens": 4096}, "llm:node:model:0:done": {"total_tokens": None}}
    with pytest.raises(DomainError) as failure:
        DbLlmJournal._budget(records, PolicyLlmConfig(max_tokens=4096), model=1, tokens=1)
    assert failure.value.code == "LLM_BUDGET_EXCEEDED"


def test_llm_coverage_requires_final_evidence_even_for_legacy_graph():
    raw = bundle()
    assert replay_coverage(raw, [{"node_id": "llm", "status": "OK"}], include_lists=False).covered == 0
    assert replay_coverage(raw, [{"node_id": "llm", "status": "OK", "evidence_key": "llm:final", "llm_evidence": {}}], include_lists=False).covered == 1


@pytest.mark.parametrize("message,reason", [({"content": ""}, "stop"), ({"content": "truncated"}, "length"), ({"refusal": "no"}, "stop"), ({"content": "text", "tool_calls": [{"id": "x", "type": "wrong"}]}, "tool_calls"), ({"content": "text"}, "tool_calls")])
def test_protocol_does_not_accept_empty_refused_truncated_or_malformed(message, reason):
    with pytest.raises(DomainError):
        HttpModelTransport._parse({"choices": [{"message": message, "finish_reason": reason}]}, None)


async def test_physical_transport_has_no_retry_and_enforces_response_limit():
    calls = []

    def reject(request):
        calls.append(request)
        return httpx.Response(503, json={"secret": "must not leak"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(reject)) as client:
        with pytest.raises(DomainError) as failure:
            await HttpModelTransport(client, allowed_hosts=("example.com",)).complete({}, base_url="https://example.com/v1", api_key="secret", request_seconds=1)
    assert failure.value.code == "LLM_PROVIDER_REJECTED" and "must not leak" not in str(failure.value)
    assert len(calls) == 1
    response = {"choices": [{"message": {"content": "a" * 200}, "finish_reason": "stop"}]}
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=json.dumps(response)))) as client:
        with pytest.raises(DomainError) as failure:
            await HttpModelTransport(client, max_bytes=20, allowed_hosts=("example.com",)).complete({}, base_url="https://example.com/v1", api_key="secret", request_seconds=1)
    assert failure.value.code == "LLM_RESPONSE_TOO_LARGE"


def test_current_model_endpoint_and_capability_revocation_never_become_execution_fallback():
    from agent_platform.modules.policies.llm.assets import PolicyLlmAssets
    from agent_platform.modules.policies.llm.contracts import PolicyAssetBinding
    from agent_platform.shared.execution_errors import ExecutionErrorBoundary, FailureOrigin

    fixed = PolicyAssetBinding.model_validate(bundle()["model_bindings"]["model"])
    config = PolicyLlmConfig(model_ref="model", model_id="test", output_mode="json_schema")
    changes = [("base_url", "https://other.invalid/v1", FailureOrigin.INTEGRITY), ("capabilities", {"structured_output": False}, FailureOrigin.AUTHORIZATION)]
    for name, value, expected in changes:
        with pytest.raises(DomainError) as failure:
            PolicyLlmAssets.require_current(fixed, config, {**fixed.config, name: value})
        assert ExecutionErrorBoundary.in_node(failure.value) == expected


async def test_request_deadline_is_total_and_retains_unknown_semantics():
    import asyncio

    async def slow(request):
        await asyncio.sleep(1)
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(slow)) as client:
        with pytest.raises(DomainError) as failure:
            await HttpModelTransport(client, allowed_hosts=("example.com",)).complete({}, base_url="https://example.com/v1", api_key="synthetic", request_seconds=0.01)
    assert failure.value.code == "LLM_OUTCOME_UNKNOWN"


def test_non_llm_incomplete_draft_keeps_dependency_validation_empty():
    selection = draft_llm_selection({"schema_version": 2, "graph": {"nodes": []}})
    assert selection.configs == () and selection.model_bindings == {}


@pytest.mark.parametrize("stage", ["get", "batch", "malformed"])
async def test_replay_storage_and_parse_failures_cannot_be_execution_fallback(stage):
    from test_policy_execution import execution_context

    from agent_platform.modules.policies.llm.evidence import LlmEvidence
    from agent_platform.modules.policies.llm.runtime_contracts import LlmNodeRequest
    from agent_platform.orchestration.policy_runner import (
        EvaluationError,
        PolicyRunner,
        RunnerOptions,
    )
    from agent_platform.shared.execution_errors import FailureOrigin

    plan = PolicyCompiler().compile_snapshot(bundle())
    context = execution_context()
    request = LlmNodeRequest(plan=plan, node=plan.bundle.graph.nodes[0], inputs={})
    prefix = LlmEvidence.prefix(LlmEvidence.identity(request, context))

    class BrokenEvidence:
        async def get(self, key):
            if stage == "get":
                raise OSError("synthetic read fault")
            if stage == "malformed":
                return {"support": 123, "value": []}
            return {"support": {prefix + "start": "a"*64}}

        async def get_many(self, keys):
            raise OSError("synthetic batch fault")

        async def put(self, key, value):
            raise AssertionError("回放不得创建采集证据")

    with pytest.raises(EvaluationError) as failure:
        await PolicyRunner(options=RunnerOptions(replay=True)).evaluate(plan, {}, context, BrokenEvidence())
    assert failure.value.code == "LLM_EVIDENCE_MISMATCH" and failure.value.origin == FailureOrigin.INTEGRITY


def test_draft_asset_capacity_rejects_before_database_lookup():
    fixed = bundle()["model_bindings"]["model"]
    with pytest.raises(DomainError):
        draft_llm_selection({"schema_version": 2, "model_bindings": {f"model_{index}": fixed for index in range(65)}})


@pytest.mark.parametrize("provider", ["openai", "openai-compatible", "anthropic"])
async def test_model_credentials_do_not_follow_redirects(provider):
    """即使上层复用的是默认允许跳转的客户端，也只能访问配置端点一次。"""
    seen = []
    def respond(request):
        seen.append(request)
        return httpx.Response(307, headers={"Location": "https://unexpected.invalid/token"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond), follow_redirects=True) as client:
        with pytest.raises(DomainError) as failed:
            await HttpModelTransport(client, allowed_hosts=("example.com",)).complete({"messages": [{"role": "user", "content": "OK"}]},
                base_url="https://example.com/v1", api_key="protocol-key", request_seconds=1, provider=provider)
    assert failed.value.code == "LLM_PROVIDER_REJECTED"
    assert len(seen) == 1
    assert ipaddress.ip_address(seen[0].url.host)
    assert seen[0].headers["host"] == "example.com"
    assert "protocol-key" not in str(failed.value)
