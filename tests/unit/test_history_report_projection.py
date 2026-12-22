"""固定图/字段窄投影的手算边界；真实SQL预算另由MySQL集成测试验证。"""

from datetime import UTC, datetime

from agent_platform.modules.history.report_projection import ReportRunMetadata, _nodes


def metadata(schema_version: int | None = 2) -> ReportRunMetadata:
    return ReportRunMetadata(internal_id=1,
        id="run",
        policy_id="policy",
        kind="RULE",
        status="SUCCEEDED",
        policy_version=1,
        candidate_change_id=None,
        candidate_revision=None,
        bundle_digest="a" * 64,
        created_at=datetime.now(UTC),
        completed_at=None,
        source_run_id=None,
        schema_version=schema_version,
        graph_bytes=100,
        trace_bytes=100,
        result_bytes=2,
        trace_truncated=False,
    )


def test_list_lookup_quality_has_no_fabricated_historical_feature_fields():
    nodes = [{"id": "lookup", "kind": "list_lookup", "config": {"list_ref": "blocked"}}]
    trace = [{"node_id": "lookup", "status": "OK", "field_evidence": {}}]
    projected = _nodes(nodes, trace, {}, metadata())
    assert projected and len(projected) == 1
    assert projected[0].kind == "list_lookup" and projected[0].status == "OK"
    assert projected[0].field_contract_known and projected[0].fields == ()
    missing = _nodes(nodes, [], {}, metadata())
    assert missing and missing[0].status == "UNKNOWN"


def field(owner_kind: str, owner_ref: str, name: str, status: str = "OK") -> dict:
    return {
        "definition_ref": {
            "owner_kind": owner_kind,
            "owner_ref": owner_ref,
            "feature_name": name,
            "bundle_digest": "a" * 64,
            "contract_digest": "b" * 64,
        },
        "value_schema_digest": "c" * 64,
        "unit": "count",
        "status": status,
        "consumable": status == "OK",
        "degraded": status == "MISSING",
        "as_of_time": "2026-10-01T00:00:00Z",
        "captured_at": "2026-10-01T00:00:00Z",
    }


def test_fixed_operation_and_node_fields_match_their_own_evidence():
    nodes = [
        {"id": "source", "kind": "data", "config": {"operation_ref": "fetch"}},
        {"id": "derived", "kind": "feature", "config": {"features": {"count": {}}}},
    ]
    trace = [
        {
            "node_id": "source",
            "status": "MISSING",
            "field_evidence": {"amount": field("operation", "fetch", "amount", "MISSING")},
        },
        {
            "node_id": "derived",
            "status": "OK",
            "field_evidence": {"count": field("node", "derived", "count")},
        },
    ]
    result = _nodes(nodes, trace, {"fetch": ["amount"]}, metadata())
    assert result and len(result) == 2
    assert result[0].fields == ("MISSING",) and result[0].status == "MISSING"
    assert result[1].fields == ("OK",) and result[1].field_contract_known
    trace[1]["field_evidence"]["count"] = field("node", "unrelated", "count")
    result = _nodes(nodes, trace, {"fetch": ["amount"]}, metadata())
    assert result and result[1].fields == ("UNKNOWN",)


def test_duplicate_trace_and_missing_node_are_unknown_not_zero():
    nodes = [
        {"id": "data", "kind": "data", "config": {"operation_ref": "fetch"}},
        {"id": "feature", "kind": "feature", "config": {"features": {"count": {}}}},
    ]
    trace = [{"node_id": "data", "status": "OK"}, {"node_id": "data", "status": "ERROR"}]
    result = _nodes(nodes, trace, {"fetch": ["amount"]}, metadata())
    assert result and [item.status for item in result] == ["UNKNOWN", "UNKNOWN"]
    assert [item.fields for item in result] == [("UNKNOWN",), ("UNKNOWN",)]


def test_old_contract_and_unknown_graph_are_not_reported_as_complete():
    nodes = [{"id": "data", "kind": "data", "config": {"operation_ref": "fetch"}}]
    old = _nodes(nodes, [{"node_id": "data", "status": "OK"}], {"fetch": []}, metadata(1))
    assert old and old[0].status == "OK" and not old[0].field_contract_known
    unversioned = _nodes(nodes, [{"node_id": "data", "status": "OK"}], {}, metadata(None))
    assert unversioned and unversioned[0].status == "OK" and not unversioned[0].field_contract_known
    assert _nodes(nodes, [], {}, metadata(99)) is None
    assert _nodes([nodes[0], nodes[0]], [], {}, metadata()) is None
    assert _nodes(None, [], {}, metadata()) is None


def test_skipped_nodes_have_unknown_field_evidence_unless_persisted():
    result = _nodes(
        [{"id": "feature", "kind": "feature", "config": {"features": {"count": {}}}}],
        [{"node_id": "feature", "status": "SKIPPED", "field_evidence": {}}],
        {},
        metadata(),
    )
    assert result and result[0].status == "SKIPPED"
    assert result[0].fields == ("UNKNOWN",)


def test_replay_data_accepts_only_its_authorized_source_digest():
    """回放数据沿用源身份；派生特征必须属于本次包，任意第三方摘要不能混入。"""
    meta = metadata().model_copy(
        update={"kind": "REPLAY", "bundle_digest": "d" * 64, "replay_source_digest": "a" * 64}
    )
    nodes = [
        {"id": "source", "kind": "data", "config": {"operation_ref": "fetch"}},
        {"id": "derived", "kind": "feature", "config": {"features": {"count": {}}}},
    ]
    trace = [
        {
            "node_id": "source",
            "status": "OK",
            "field_evidence": {"amount": field("operation", "fetch", "amount")},
        },
        {
            "node_id": "derived",
            "status": "OK",
            "field_evidence": {"count": field("node", "derived", "count")},
        },
    ]
    result = _nodes(nodes, trace, {"fetch": ["amount"]}, meta)
    assert result and result[0].fields == ("OK",) and result[1].fields == ("UNKNOWN",)
    trace[0]["field_evidence"]["amount"]["definition_ref"]["bundle_digest"] = "e" * 64
    result = _nodes(nodes, trace, {"fetch": ["amount"]}, meta)
    assert result and result[0].fields == ("UNKNOWN",)
    result = _nodes(nodes, trace, {"fetch": ["amount"]}, metadata())
    assert result and result[0].fields == ("UNKNOWN",)
