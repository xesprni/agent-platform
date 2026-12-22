"""名单已下线：旧快照仍可读取，预检和执行准备均明确拒绝，不产生新查询。"""
from pathlib import Path

import pytest

from agent_platform.modules.policies.compiler import PolicyCompiler, content_digest
from agent_platform.modules.policies.schemas import PolicyBundle
from agent_platform.shared.contracts import DomainError


def test_old_list_bundle_remains_readable() -> None:
    bundle = PolicyBundle.model_validate_json(Path("tests/fixtures/list_policy_bundle.json").read_text())
    assert bundle.list_bindings
    assert any(node.kind.value == "list_lookup" for node in bundle.graph.nodes)


@pytest.mark.parametrize("snapshot", [False, True])
def test_retired_list_cannot_compile_or_start(snapshot: bool) -> None:
    bundle = PolicyBundle.model_validate_json(Path("tests/fixtures/list_policy_bundle.json").read_text())
    raw = bundle.model_dump(mode="json")
    with pytest.raises(DomainError) as error:
        if snapshot:
            PolicyCompiler().compile_snapshot(raw, content_digest(raw))
        else:
            PolicyCompiler().compile(bundle)
    assert error.value.code == "LIST_FEATURE_REMOVED"
