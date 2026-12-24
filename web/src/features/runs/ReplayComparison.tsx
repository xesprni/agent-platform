import { Reference } from "../../components/DebugMode";
/** 回放比较保持执行结论与可消费结果差异分离，不把相同兜底当成验证通过。 */
import { useCallback } from "react";
import { Link } from "react-router-dom";
import { z } from "zod";
import { api } from "../../api/client";
import { jsonObject } from "../../api/contracts";
import { resultSourceSchema } from "../../api/policyFallbackContracts";
import {
  Button,
  JsonDetails,
  Loading,
  MetadataList,
  Panel,
  Status,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";

const replayComparisonSchema = z
  .object({
    run_id: z.string(),
    source_run_id: z.string(),
    status: z.string(),
    result: jsonObject.nullable(),
    source_result: jsonObject.nullable(),
    effective_result: jsonObject.nullable(),
    source_effective_result: jsonObject.nullable(),
    result_source: resultSourceSchema,
    source_result_source: resultSourceSchema,
    behavior_changed: z.boolean().nullable(),
    effective_result_changed: z.boolean().nullable(),
  })
  .passthrough();

function sourceLabel(source: z.infer<typeof resultSourceSchema>): string {
  switch (source) {
    case "EXECUTION":
      return "执行结果";
    case "FALLBACK":
      return "兜底结果";
    case "NONE":
      return "无结果";
  }
}

export function ReplayComparison({ runId }: { runId: string }) {
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/replays/${encodeURIComponent(runId)}`,
          replayComparisonSchema,
          { signal },
        ),
      [runId],
    ),
  );
  return (
    <Panel title="回放结果比较">
      <Button onClick={query.reload} disabled={query.loading}>
        刷新比较
      </Button>
      <Loading {...query} retry={query.reload} />
      {query.data && (
        <>
          <MetadataList
            items={[
              {
                label: "原运行",
                value: (
                  <Link
                    to={`/runs/${encodeURIComponent(query.data.source_run_id)}`}
                  >
                    <Reference value={query.data.source_run_id} />
                  </Link>
                ),
              },
              {
                label: "回放状态",
                value: <Status value={query.data.status} />,
              },
              {
                label: "原结果来源",
                value: sourceLabel(query.data.source_result_source),
              },
              {
                label: "回放结果来源",
                value: sourceLabel(query.data.result_source),
              },
              {
                label: "执行结果差异",
                value:
                  query.data.behavior_changed === null
                    ? "不可比较（双方须执行成功）"
                    : query.data.behavior_changed
                      ? "已变化"
                      : "一致",
              },
              {
                label: "有效结果或来源差异",
                value:
                  query.data.effective_result_changed === null
                    ? "尚未完成比较"
                    : query.data.effective_result_changed
                      ? "已变化"
                      : "一致",
              },
            ]}
          />
          <p className="muted">
            兜底相同不代表策略执行成功或验证通过。回放只使用固定快照，不对外投递。
          </p>
          <JsonDetails
            title="原运行有效结果"
            value={query.data.source_effective_result}
          />
          <JsonDetails
            title="回放有效结果"
            value={query.data.effective_result}
          />
          <JsonDetails title="完整回放比较" value={query.data} />
        </>
      )}
    </Panel>
  );
}
