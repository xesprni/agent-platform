"""内置指南的真实 ZEN 示例、平台编译契约及运行文件投影。"""

import json
import posixpath
import re
from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest
import zen
from pydantic import TypeAdapter

from agent_platform.modules.agents.builtin_skills import ZenJdmSkillTemplate
from agent_platform.modules.agents.skill_package import SkillPackage
from agent_platform.modules.agents.skill_plan import SkillPresentationPlan
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.jdm_contract import JdmContract
from agent_platform.modules.policies.kafka_input_mapping import (
    KafkaInputMapper,
    MessageSchemaContract,
)
from agent_platform.modules.policies.schemas import JsonObject, PolicyBundle
from agent_platform.orchestration.policy_runner import PolicyRunner
from agent_platform.shared.contracts import DomainError, ExecutionContext
from agent_platform.shared.json import digest


def test_template_links_resolve_and_runtime_mount_has_all_attachments():
    command = ZenJdmSkillTemplate.command()
    package = SkillPackage.create(command.content, tuple(command.files))
    paths = {item.path for item in command.files}
    markdown = {"SKILL.md": command.content} | {
        item.path: item.content for item in command.files if item.path.endswith(".md")
    }
    for source, content in markdown.items():
        for target in re.findall(r"\]\(([^)]+)\)", content):
            if target.startswith(("https://", "http://", "#")):
                continue
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(source), target))
            assert resolved in paths, f"{source} 引用了未安装附件 {target}"
    assert package.file_count == 16
    assert (
        next(item.content for item in command.files if item.path == "examples/expression.jdm.json")
        == JdmContract.EXAMPLE_JSON
    )
    uid = ZenJdmSkillTemplate.asset_uid("synthetic-tenant")
    plan = SkillPresentationPlan.create([{"id": uid, **package.to_config()}])
    assert plan.skills[0].runtime_name == ZenJdmSkillTemplate.KEY
    assert len(plan.skills[0].files) == package.file_count
    assert all(
        item.path.startswith(f"/skills/{uid}/{ZenJdmSkillTemplate.KEY}/")
        for item in plan.skills[0].files
    )


def test_stable_identity_is_per_tenant_and_independent_of_display_name(monkeypatch):
    first = ZenJdmSkillTemplate.asset_uid("tenant-one")
    monkeypatch.setattr(ZenJdmSkillTemplate, "NAME", "用户修改显示名称")
    assert ZenJdmSkillTemplate.asset_uid("tenant-one") == first
    assert ZenJdmSkillTemplate.asset_uid("tenant-two") != first


def test_shipped_fallback_action_example_uses_real_contract_and_compiler():
    """从实际安装指南取出示例，验证具名工具动作与策略编译契约一致。"""
    from agent_platform.modules.changes.component_schemas import PatchCandidateCommand

    guide = next(
        item.content
        for item in ZenJdmSkillTemplate.command().files
        if item.path == "references/configuration.md"
    )
    action = next(
        json.loads(block)
        for block in re.findall(r"```json\n(.*?)\n```", guide, re.DOTALL)
        if '"set_fallback"' in block
    )
    patch = PatchCandidateCommand.model_validate(
        {"change_id": "example", "expected_revision": 1, "actions": [action]}
    )
    assert patch.actions[0].action == "set_fallback"
    plan = PolicyCompiler().compile_snapshot(
        {
            "schema_version": 2,
            "graph": {"nodes": [{"id": "out", "kind": "output"}]},
            "output_schema": {
                "type": "object",
                "properties": {"decision": {"type": "string"}},
                "required": ["decision"],
            },
            "fallback": action["value"],
        }
    )
    assert plan.bundle.fallback is not None
    assert plan.bundle.fallback.result == {"decision": "REVIEW"}


@pytest.mark.parametrize(
    ("rule_ref", "inputs", "expected"),
    [
        ("expression.jdm.json", {"value": 23}, {"copy": 23}),
        ("nested.jdm.json", {"value": 47}, {"copy": 47}),
        ("table.jdm.json", {"value": -3}, {"category": "NEGATIVE"}),
        ("table.jdm.json", {"value": 0}, {"category": "NON_NEGATIVE"}),
        ("table.jdm.json", {"value": 9}, {"category": "NON_NEGATIVE"}),
    ],
)
def test_shipped_examples_compile_in_platform_and_execute_in_real_zen(rule_ref, inputs, expected):
    rules = {
        item.path.rsplit("/", 1)[-1]: json.loads(item.content)
        for item in ZenJdmSkillTemplate.command().files
        if item.path.endswith(".jdm.json")
    }
    output_field = next(iter(expected))
    plan = PolicyCompiler().compile_snapshot(
        {
            "schema_version": 2,
            "graph": {
                "nodes": [
                    {
                        "id": "evaluate",
                        "kind": "ruleset",
                        "bindings": {"value": "request.value"},
                        "config": {"rule_ref": rule_ref},
                    },
                    {
                        "id": "result",
                        "kind": "output",
                        "bindings": {output_field: f"nodes.evaluate.{output_field}"},
                    },
                ],
                "edges": [],
            },
            "rules": rules,
        }
    )
    assert set(plan.bundle.rules) == set(rules)
    engine = zen.ZenEngine({"loader": lambda name: json.dumps(rules[name])})
    for content in rules.values():
        engine.create_decision(json.dumps(content)).validate()
    assert engine.evaluate(rule_ref, inputs)["result"] == expected


def _kafka_example(name: str) -> JsonObject:
    """从真实安装附件读取示例，防止测试绕过模板资源清单。"""
    content = next(
        item.content
        for item in ZenJdmSkillTemplate.command().files
        if item.path == f"examples/kafka-{name}.json"
    )
    return TypeAdapter(JsonObject).validate_json(content)


class _NoDataSnapshots:
    """纯规则示例不应访问采集快照，意外取数立即失败。"""

    async def get(self, key: str) -> None:
        raise AssertionError("纯映射示例不应读取采集快照")

    async def put(self, key: str, value: JsonObject) -> None:
        raise AssertionError("纯映射示例不应保存采集快照")


async def test_shipped_kafka_example_maps_compiles_and_executes() -> None:
    """示例经过正式映射器和Runner，输入映射与规则金额输出保持一致。"""
    raw_bundle = _kafka_example("policy")
    bundle = PolicyBundle.model_validate(raw_bundle)
    assert bundle.kafka_inputs is not None
    mapping = bundle.kafka_inputs.entries[0]
    schema = _kafka_example("schema")
    sample = _kafka_example("message")
    original = deepcopy(sample)
    assert mapping.source_schema == schema
    assert mapping.source_schema_digest == digest(schema)
    assert bundle.rules["expression.jdm.json"] == json.loads(JdmContract.EXAMPLE_JSON)
    MessageSchemaContract.validate_value(schema, sample)
    command = KafkaInputMapper.map(mapping, sample, "example-order")
    inputs = KafkaInputMapper.inputs(command)
    assert command.business_id == "EXAMPLE-ORDER-001"
    assert inputs["amount"] == 1000
    assert inputs["event_time"] == "2026-11-02T02:00:00Z"
    assert inputs["data"] == {"amount": 1000, "order": original["order"]}
    result = await PolicyRunner().evaluate(
        PolicyCompiler().compile_snapshot(raw_bundle),
        inputs,
        ExecutionContext(
            tenant_id="skill-example-tenant",
            actor_id="skill-example-actor",
            run_id="skill-example-run",
            deadline=datetime.now(UTC) + timedelta(seconds=30),
            as_of_time=command.event_time,
            attempt_token="skill-example-attempt",
        ),
        _NoDataSnapshots(),
    )
    assert result.result == {"business_id": "EXAMPLE-ORDER-001", "amount": 1000}
    assert sample == original


def test_shipped_kafka_schema_rejects_wrong_amount_without_echoing_value() -> None:
    """声明的金额类型真实参与预执行校验，错误不回显业务原值。"""
    bundle = PolicyBundle.model_validate(_kafka_example("policy"))
    assert bundle.kafka_inputs is not None
    sample = _kafka_example("message")
    order = sample["order"]
    assert isinstance(order, dict)
    private_value = "private-order-amount"
    order["amount"] = private_value
    with pytest.raises(DomainError) as rejected:
        KafkaInputMapper.map(bundle.kafka_inputs.entries[0], sample, "example-order")
    assert rejected.value.code == "KAFKA_SCHEMA_MISMATCH"
    assert private_value not in str(rejected.value)
