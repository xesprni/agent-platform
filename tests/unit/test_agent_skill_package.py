"""Skill文本包与SDK初始化状态的边界；不访问数据库、网络或宿主文件。"""

from copy import deepcopy

import pytest
from deepagents.backends.utils import create_file_data
from pydantic import ValidationError

from agent_platform.adapters.agent_runtime.file_limits import StateFileLimits
from agent_platform.adapters.agent_runtime.skill_files import SkillFileProjection
from agent_platform.modules.agents.schemas import CreateSkillCommand, UpdateSkillAssetCommand
from agent_platform.modules.agents.skill_package import SkillPackage, SkillTextFile
from agent_platform.modules.agents.skill_plan import SkillPresentationPlan
from agent_platform.shared.contracts import DomainError


@pytest.mark.parametrize("path", ["../a", "/a", "a//b", "a/./b", "a\\b", "a/%2e/b", "http:x", "refs/SKILL.md", "skill.MD/x", "x\x00.py", "x\n.py"])
def test_rejects_ambiguous_relative_path(path):
    with pytest.raises(ValidationError):
        SkillTextFile(path=path, content="text")


def test_normalization_order_and_content_are_stable():
    raw = {"content": "---\nname: sample\n---\n  不改正文\n", "files": [
        {"path": "scripts/z.py", "content": "print('x')\n"},
        {"path": "references/cafe\u0301.md", "content": ""},
    ]}
    before = deepcopy(raw)
    package = SkillPackage.from_config(raw)
    assert [file.path for file in package.files] == ["references/café.md", "scripts/z.py"]
    assert package.content == raw["content"] and raw == before
    assert SkillPackage.from_config(package.to_config()).to_config() == package.to_config()


@pytest.mark.parametrize("paths", [("A.py", "a.py"), ("ß.py", "SS.py"), ("refs", "refs/a.md"), ("REFS/a.md", "refs")])
def test_casefold_and_directory_prefix_conflicts(paths):
    with pytest.raises(DomainError) as failure:
        SkillPackage.create("root", tuple(SkillTextFile(path=path, content="") for path in paths))
    assert failure.value.code == "SKILL_PACKAGE_INVALID"


def test_utf8_root_count_and_package_budget_are_independent():
    with pytest.raises(ValidationError):
        SkillTextFile(path="refs/a", content="中" * 85334)
    with pytest.raises(ValidationError):
        SkillTextFile(path="refs/a", content="\ud800")
    with pytest.raises(DomainError):
        SkillPackage.create("a" * 64001)
    with pytest.raises(DomainError) as large:
        SkillPackage.create("a" * 30000, (SkillTextFile(path="a.txt", content="a" * 250000), SkillTextFile(path="b.txt", content="b" * 250000)))
    assert large.value.code == "SKILL_PACKAGE_TOO_LARGE"
    files = tuple(SkillTextFile(path=f"refs/{number}.txt", content="") for number in range(63))
    assert SkillPackage.create("root", files).file_count == 64
    with pytest.raises(DomainError):
        SkillPackage.create("root", (*files, SkillTextFile(path="extra", content="")))


def test_missing_files_is_single_entry_but_null_or_wrong_values_are_not_hidden():
    assert SkillPackage.from_config({"content": "root"}).files == ()
    for value in (None, "not-an-array", [{"path": "refs/a", "content": 3}]):
        with pytest.raises(DomainError):
            SkillPackage.from_config({"content": "root", "files": value})


def test_update_omission_preserves_files_and_explicit_empty_clears():
    assert "files" not in UpdateSkillAssetCommand(expected_revision=1).model_dump(exclude_unset=True)
    assert UpdateSkillAssetCommand(expected_revision=1, files=[]).model_dump(exclude_unset=True)["files"] == []
    with pytest.raises(ValidationError):
        UpdateSkillAssetCommand(expected_revision=1, files=None)
    with pytest.raises(DomainError):
        CreateSkillCommand(name="冲突包", content="root", files=[SkillTextFile(path="a", content=""), SkillTextFile(path="a/b", content="")])


def test_fixed_plan_mounts_all_files_and_removes_only_old_skill_paths():
    snapshot = {"id": "sample-id", "content": "入口", "files": [
        {"path": "refs/fields.md", "content": "固定字段"}, {"path": "scripts/main.py", "content": "print('fixed')"},
    ]}
    before = deepcopy(snapshot)
    plan = SkillPresentationPlan.create([snapshot])
    expected_root = "/skills/sample-id/skill-sample-id/"
    assert {file.path for file in plan.skills[0].files} == {expected_root + "SKILL.md", expected_root + "refs/fields.md", expected_root + "scripts/main.py"}
    usage = SkillFileProjection.preview(plan)
    assert usage.file_count == 3 and 0 < usage.state_bytes < StateFileLimits.MAX_BYTES
    delta = SkillFileProjection.mount(plan, {"/skills/old/old.txt": create_file_data("old"), "/workspace/keep.md": create_file_data("keep")})
    assert delta["/skills/old/old.txt"] is None
    assert "/workspace/keep.md" not in delta and snapshot == before
    assert expected_root + "scripts/main.py" in delta
    with pytest.raises(DomainError) as large:
        SkillFileProjection.mount(plan, {"/workspace/large.txt": create_file_data("x" * StateFileLimits.MAX_BYTES)})
    assert large.value.code == "SKILL_RUNTIME_BUDGET_EXCEEDED"
