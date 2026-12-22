"""不依赖数据库的工具注册门禁：独立审计清单与强制人工中断契约。

只读生产注册表，不导入集成fixture；新增工具必须显式登记审计工具族。
真实Factory、网关和ORM边界由test_agent_tool_error_contract集成测试验证。
"""

from typing import Final

from agent_platform.modules.agents.tools.registry import BuiltinToolRegistry


class AuditedToolContracts:
    """各族均在固定权限检查之外保留输入拒绝；外部派发与人工中断另有边界。"""

    FAMILIES: Final = {
        "rules": frozenset({
            "rules.list", "rules.get", "rules.create_draft", "rules.save_draft",
            "rules.check", "rules.diff", "rules.simulate", "rules.submit_review",
            "rules.publish", "rules.create_policy", "rules.list_versions", "rules.list_drafts",
            "rules.rollback", "rules.delete_policy", "rules.patch_draft", "rules.rulesets.list",
            "rules.rulesets.get", "rules.rulesets.upsert", "rules.rulesets.delete",
            "rules.kafka_input_sources.list", "rules.kafka_input_sources.get", "rules.kafka_inputs.preview",
        }),
        "data_operations": frozenset({
            "data_operations.list", "data_operations.get", "data_operations.upsert",
            "data_operations.delete", "data_operations.validate",
        }),
        "skills": frozenset({"skills.list", "skills.get", "skills.create", "skills.update", "skills.delete", "skills.list_versions"}),
        "history": frozenset({"history.list", "history.trace", "history.replay", "history.report"}),
        "connections": frozenset({"connections.list", "connections.get", "connections.test"}),
        "database_receipts": frozenset({"database.receipts.list", "database.receipts.get"}),
        "database": frozenset({"database.execute"}),
        "doris": frozenset({"doris.list_tables", "doris.describe_table", "doris.query"}),
    }
    FORCED_INTERRUPTS: Final = frozenset({"rules.publish", "rules.rollback", "rules.delete_policy"})


def test_every_registered_tool_requires_an_audited_family() -> None:
    """新目录项没有对应审计条目即失败，不能靠默认恢复策略静默放行。"""
    expected = {
        name: family for family, names in AuditedToolContracts.FAMILIES.items() for name in names
    }
    actual = {tool.name: tool.family for tool in BuiltinToolRegistry.entries()}
    assert actual == expected


def test_recovery_does_not_remove_forced_human_interrupts() -> None:
    """错误反馈不改变发布、回退、删除的人工治理，不为了通过测试解除中断。"""
    actual = {tool.name for tool in BuiltinToolRegistry.entries() if tool.forced_interrupt}
    assert actual == AuditedToolContracts.FORCED_INTERRUPTS


def test_every_tool_has_source_stage_and_executable_behavior_evidence() -> None:
    """独立审计矩阵覆盖业务阶段与真实用例；不把统一schema拒绝当完整业务覆盖。

    本门禁只检查目录与证据引用完整性；引用的集成测试必须另在隔离环境实际运行，
    其存在不能替代通过记录，也不代表每个工具的所有可能业务分支都已验证。
    """
    import ast
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    rows = json.loads((root / "tests/fixtures/agents/tool_recovery_matrix.json").read_text())
    mapped: list[str] = []
    for row in rows:
        assert row["stage"] and (root / row["source"]).is_file()
        assert row["tools"]
        mapped.extend(row["tools"])
        for reference in (row["ordinary_case"], row["stop_case"], *row.get("additional_cases", [])):
            filename, name = reference.split("::")
            assert filename != "tests/integration/test_agent_tool_error_contract.py", "业务证据不能只指向schema遍历"
            definitions = ast.parse((root / filename).read_text())
            assert any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
                       for node in definitions.body), reference
    assert len(mapped) == len(set(mapped)), "一个工具只能归属一个明确阶段条目"
    assert set(mapped) == BuiltinToolRegistry.names()
