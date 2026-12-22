"""验收目标的真实版本、混接、节点存活及 SDK 最低版本回归。"""

# ruff: noqa: E402
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.database_versions import (
    DatabaseVersionError,
    DatabaseVersionLimits,
    validate_doris_cluster,
    validate_mysql_version,
)


def node(build: str, alive: bool | str = True) -> dict[str, object]:
    """只构造源元数据契约字段，避免把地址等无关信息混入断言。"""
    return {"Version": build, "Alive": alive}


@pytest.mark.parametrize("release", ["2.0.15", "2.1.11", "4.0.1", "4.1.0"])
def test_doris_target_lines_accept_actual_build_suffixes(release: str) -> None:
    build = f"doris-{release}-rc03-5960d4cea0e"
    verified = validate_doris_cluster([node(build)], [node(build, "true")], release[:3])
    assert verified.frontends[0].build == build
    assert verified.backends[0].release == tuple(int(part) for part in release.split("."))


def test_doris_version_is_not_the_mysql_compatibility_handshake() -> None:
    with pytest.raises(DatabaseVersionError, match="Doris 2.0/2.1/4.0/4.1"):
        validate_doris_cluster([node("5.7.99")], [node("5.7.99")])


@pytest.mark.parametrize(
    ("frontend", "backend"),
    [("doris-2.1.11", "doris-4.1.0"), ("doris-2.1.10", "doris-2.1.11")],
)
def test_doris_mixed_live_releases_are_rejected(frontend: str, backend: str) -> None:
    with pytest.raises(DatabaseVersionError, match="发行版本不一致"):
        validate_doris_cluster([node(frontend)], [node(backend)])


@pytest.mark.parametrize("missing", ["fe", "be"])
def test_doris_both_sides_require_a_live_node(missing: str) -> None:
    version = "doris-2.0.15"
    with pytest.raises(DatabaseVersionError, match="没有存活"):
        validate_doris_cluster([node(version, missing != "fe")], [node(version, missing != "be")])


def test_doris_dead_nodes_do_not_replace_the_actual_live_build() -> None:
    verified = validate_doris_cluster(
        [node("doris-4.1.0", "1")],
        [node("doris-2.1.11", False), node("doris-4.1.0", "TRUE")],
        "4.1.0",
    )
    assert len(verified.backends) == 1
    assert verified.backends[0].release == (4, 1, 0)


@pytest.mark.parametrize("expected", ["2.0", "2.1.10", "2.10"])
def test_doris_expected_version_is_not_a_loose_substring(expected: str) -> None:
    with pytest.raises(DatabaseVersionError, match="预期版本不符"):
        validate_doris_cluster([node("doris-2.1.11")], [node("doris-2.1.11")], expected)


@pytest.mark.parametrize("expected", ["", "2", "2.1.", "2.1.11-rc01", "2.1\n"])
def test_expected_version_rejects_incomplete_or_freeform_values(expected: str) -> None:
    with pytest.raises(DatabaseVersionError, match="major.minor"):
        validate_doris_cluster([node("doris-2.1.11")], [node("doris-2.1.11")], expected)


@pytest.mark.parametrize(
    "metadata", [{"Alive": True}, {"Version": "doris-4.1.0"}, {"Alive": True, "Version": None}]
)
def test_doris_missing_version_or_liveness_is_not_success(metadata: dict[str, object]) -> None:
    with pytest.raises(DatabaseVersionError):
        validate_doris_cluster([metadata], [node("doris-4.1.0")])


def test_doris_metadata_has_a_node_budget_and_does_not_echo_rows() -> None:
    oversized = [node("doris-4.1.0")] * (DatabaseVersionLimits.MAX_CLUSTER_NODES + 1)
    with pytest.raises(DatabaseVersionError, match="预算"):
        validate_doris_cluster(oversized, [node("doris-4.1.0")])
    with pytest.raises(DatabaseVersionError) as rejected:
        validate_doris_cluster([{"Host": "private-node-secret"}], [node("doris-4.1.0")])
    assert "private-node-secret" not in str(rejected.value)


@pytest.mark.parametrize("build", ["8.0.19", "8.0.44-commercial", "8.4.6", "8.4.6-log"])
def test_mysql_target_releases_keep_the_actual_build(build: str) -> None:
    verified = validate_mysql_version(build, build[:3], require_platform_minimum=True)
    assert verified.build == build
    assert verified.major == 8


def test_sdk_minimum_is_only_applied_to_platform_targets() -> None:
    assert validate_mysql_version("8.0.18").release == (8, 0, 18)
    with pytest.raises(DatabaseVersionError, match="8.0.19"):
        validate_mysql_version("8.0.18", require_platform_minimum=True)
    assert validate_mysql_version("8.0.19", require_platform_minimum=True).release == (8, 0, 19)


@pytest.mark.parametrize("build", ["5.7.44", "9.0.1", "8.1.0", "8.0.19-MariaDB", "doris-4.1.0"])
def test_mysql_rejects_other_families_and_unplanned_lines(build: str) -> None:
    with pytest.raises(DatabaseVersionError):
        validate_mysql_version(build)


def test_mysql_precise_patch_and_line_are_both_enforced() -> None:
    assert validate_mysql_version("8.0.44", "8.0.44").release == (8, 0, 44)
    with pytest.raises(DatabaseVersionError, match="预期版本不符"):
        validate_mysql_version("8.4.6", "8.0")
    with pytest.raises(DatabaseVersionError, match="预期版本不符"):
        validate_mysql_version("8.0.44", "8.0.19")
