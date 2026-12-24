import { TraceId } from "../../components/DebugMode";
/** 运行公开结果投影，不读取敏感输入；自由结果保留原始 JSON。 */
import type { z } from "zod";
import { runSchema } from "../../api/contracts";
import { RolloutShares } from "../../api/policyTraffic";
import { JsonDetails, MetadataList, Status } from "../../components/ui";
import { RunPresentation } from "./presentation";
import { BusinessIdValue } from "../../components/BusinessIdField";
import { RunResult } from "./RunResult";
export function RunSummary({
  run,
  includeRaw = true,
}: {
  run: z.infer<typeof runSchema>;
  includeRaw?: boolean;
}) {
  const workflow = run.kind === "RULE";
  const duration =
    Date.parse(run.completed_at ?? "") - Date.parse(run.created_at ?? "");
  return (
    <div className="run-summary">
      <MetadataList
        items={[
          {
            label: "业务 ID",
            value: <BusinessIdValue value={run.business_id} />,
          },
          { label: "状态", value: <Status value={run.status} /> },
          {
            label: "运行类型",
            value: workflow ? "Workflow" : RunPresentation.kind(run.kind),
          },
          { label: "运行方式", value: RunPresentation.mode(run.mode) },
          {
            label: workflow ? "Workflow 版本" : "策略版本",
            value: run.policy_version ?? "未关联",
          },
          ...(run.rollout
            ? [
                {
                  label: "灰度分流",
                  value: `${run.policy_version === run.rollout.candidate_version ? "灰度组" : "稳定组"} · 桶 ${run.rollout.bucket} · 灰度比例 ${RolloutShares.percent(run.rollout.basis_points)}%`,
                },
              ]
            : []),
          {
            label: "创建时间",
            value: run.created_at?.replace("T", " ") ?? "未提供",
          },
          ...(workflow
            ? [
                {
                  label: "完成时间",
                  value: run.completed_at?.replace("T", " ") ?? "未结束",
                },
                {
                  label: "端到端耗时",
                  value:
                    Number.isFinite(duration) && duration >= 0
                      ? `${duration} ms`
                      : "未记录",
                },
                { label: "执行尝试次数", value: run.attempt ?? "未记录" },
              ]
            : []),
        ]}
      />
      <TraceId
        value={
          typeof run.request_trace_id === "string"
            ? run.request_trace_id
            : typeof run.trace_id === "string"
              ? run.trace_id
              : undefined
        }
      />
      <RunResult evidence={run} />
      {includeRaw && <JsonDetails title="完整运行记录" value={run} />}
    </div>
  );
}
