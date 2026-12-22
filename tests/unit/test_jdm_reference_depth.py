"""嵌套规则的静态深度与锁定真实 ZEN 执行上限必须一致。"""

from datetime import UTC, datetime, timedelta

import pytest

from agent_platform.adapters.engines.zen import EmbeddedZenExecutor
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.schemas import JsonObject, PolicyBundle
from agent_platform.shared.contracts import ExecutionContext, InputRejectedError


def reference_rule(*references: str) -> JsonObject:
    """串接引用节点；同一文件内的多个引用不应被累计为嵌套深度。"""
    nodes: list[JsonObject] = [{"id": "input", "name": "输入", "type": "inputNode"}]
    nodes.extend(
        {"id": f"ref_{index}", "name": "固定引用", "type": "decisionNode", "content": {"key": name}}
        for index, name in enumerate(references)
    )
    nodes.append({"id": "output", "name": "输出", "type": "outputNode"})
    return {
        "nodes": nodes,
        "edges": [
            {"id": f"edge_{index}", "type": "edge", "sourceId": source["id"], "targetId": target["id"]}
            for index, (source, target) in enumerate(zip(nodes, nodes[1:], strict=False))
        ],
    }


def rule_chain(length: int) -> dict[str, JsonObject]:
    """length 包含根文件与最终叶文件，不是连线或 decisionNode 个数。"""
    return {
        f"level-{index}.json": reference_rule(f"level-{index + 1}.json")
        if index + 1 < length else reference_rule()
        for index in range(length)
    }


def policy(rules: dict[str, JsonObject], root: str = "level-0.json") -> PolicyBundle:
    """只做值透传，避免业务阈值干扰引用边界检查。"""
    return PolicyBundle.model_validate({
        "schema_version": 2,
        "graph": {"nodes": [
            {"id": "rules", "kind": "ruleset", "config": {"rule_ref": root}, "bindings": {"value": "request.value"}},
            {"id": "output", "kind": "output", "bindings": {"value": "nodes.rules.value"}},
        ], "edges": []},
        "rules": rules,
    })


@pytest.mark.asyncio
async def test_thirty_two_files_execute_with_real_zen() -> None:
    """实际边界独立写为32，防止编译器和执行器一起错误收紧后测试仍通过。"""
    plan = PolicyCompiler().compile(policy(rule_chain(32)))
    now = datetime.now(UTC)
    context = ExecutionContext(
        tenant_id="depth-test", actor_id="depth-test", run_id="depth-test",
        attempt_token="depth-test", deadline=now + timedelta(seconds=10), as_of_time=now,
    )
    result = await EmbeddedZenExecutor().evaluate(plan, "level-0.json", {"value": 7}, context)
    assert result.value == {"value": 7}


def test_thirty_three_files_are_rejected_before_execution() -> None:
    with pytest.raises(InputRejectedError) as caught:
        PolicyCompiler().compile(policy(rule_chain(33)))
    assert caught.value.code == "RULE_DEPTH_EXCEEDED"
    assert 'rules["level-0.json"]' in caught.value.message
    assert "32" in caught.value.message


def test_shared_and_sibling_references_use_longest_path_not_reference_count() -> None:
    rules = rule_chain(31)
    rules["branch.json"] = reference_rule("level-0.json", "level-0.json")
    plan = PolicyCompiler().compile(policy(rules, "branch.json"))
    assert len(plan.bundle.rules) == 32


@pytest.mark.asyncio
async def test_branching_shared_chain_executes_longest_path_with_more_than_thirty_two_files() -> None:
    rules = rule_chain(30)
    rules["left.json"] = reference_rule("level-0.json")
    rules["right.json"] = reference_rule("level-0.json")
    rules["root.json"] = reference_rule("left.json", "right.json")
    plan = PolicyCompiler().compile(policy(rules, "root.json"))
    assert len(plan.bundle.rules) == 33
    now = datetime.now(UTC)
    context = ExecutionContext(
        tenant_id="depth-test", actor_id="depth-test", run_id="depth-test",
        attempt_token="depth-test", deadline=now + timedelta(seconds=10), as_of_time=now,
    )
    result = await EmbeddedZenExecutor().evaluate(plan, "root.json", {"value": 7}, context)
    assert result.value == {"value": 7}


def test_unused_rule_chain_is_checked_like_other_unused_rule_validation() -> None:
    rules = rule_chain(33)
    rules["main.json"] = reference_rule()
    with pytest.raises(InputRejectedError, match="32") as caught:
        PolicyCompiler().compile(policy(rules, "main.json"))
    assert caught.value.code == "RULE_DEPTH_EXCEEDED"


@pytest.mark.parametrize("with_deep_chain", [False, True])
def test_cyclic_reference_retains_existing_error_contract(with_deep_chain: bool) -> None:
    rules = {"a.json": reference_rule("b.json"), "b.json": reference_rule("a.json")}
    if with_deep_chain:
        rules.update(rule_chain(33))
    with pytest.raises(InputRejectedError) as caught:
        PolicyCompiler().compile(policy(rules, "a.json"))
    assert caught.value.code == "CYCLIC_RULE"
