/** 仅用于组件契约测试的合成报告，不作为实际统计或业务收益证据。 */
import type { HistoryReport, ReportStatistics } from "./types";

export function reportFixture(id = "report-a"): HistoryReport {
  const empty = { numerator: 0, denominator: 0, ratio: null };
  const rates = {
    OK: empty,
    MISSING: empty,
    STALE: empty,
    ERROR: empty,
    SKIPPED: empty,
    UNKNOWN: empty,
  };
  const version = {
    policy_version: 1,
    candidate_change_id: null,
    candidate_revision: null,
    bundle_digest: "a".repeat(64),
  };
  const side: ReportStatistics["baseline"] = {
    statuses: { SUCCEEDED: 1 },
    failure_rate: { numerator: 0, denominator: 1, ratio: 0 },
    quality: {
      nodes: rates,
      fields: rates,
      graph_unknown_runs: 1,
      field_contract_unknown_nodes: 2,
      truncated_trace_runs: 1,
    },
    timing: [
      {
        status: "SUCCEEDED",
        samples: 1,
        available: 0,
        total_ms: null,
        mean_ms: null,
      },
    ],
  };
  return {
    id,
    report_digest: "f".repeat(64),
    created_at: "2026-10-26T00:00:00Z",
    parent_run_id: "parent",
    statistics: {
      schema_version: 1,
      selection: {
        policy_id: "policy-a",
        kind: "RULE",
        window: { start: "2026-10-01T00:00:00Z", end: "2026-10-02T00:00:00Z" },
      },
      selection_method: "EXPLICIT_RUNS",
      time_field: "created_at",
      interval: "[start,end)",
      sample_count: 1,
      comparison_mode: "ORIGINAL_RECHECK",
      baselines: [version],
      candidate: null,
      decision_path: null,
      result_change: { numerator: 1, denominator: 1, ratio: 1 },
      decision_change: null,
      result_unknown: 0,
      decision_unknown: null,
      baseline: side,
      replay: side,
      evidence: [
        {
          source_run_id: "source-1",
          replay_run_id: "replay-1",
          baseline: version,
          replay_version: version,
          source_status: "SUCCEEDED",
          replay_status: "SUCCEEDED",
          source_elapsed_ms: null,
          replay_elapsed_ms: null,
          result_changed: true,
          decision_changed: null,
          excluded_reason: null,
          source_snapshot_keys: ["snapshot-1"],
          replay_snapshot_keys: [],
          snapshot_keys_truncated: true,
        },
      ],
      labels: { status: "NOT_AVAILABLE", accuracy: null, benefit: null },
      conclusion: "行为差异与证据不足",
      timing_note: "回放复用快照，耗时差异不代表生产提速",
    },
  };
}
