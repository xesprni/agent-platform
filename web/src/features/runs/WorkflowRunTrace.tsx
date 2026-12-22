/** 使用同一次运行的固定输入、节点日志和输出，显式标识缺失的证据。 */
import { z } from "zod";
import { runSchema } from "../../api/contracts";
import { JsonDetails, MetadataList } from "../../components/ui";
import { NodeTrace } from "./NodeTrace";
import { RunResult } from "./RunResult";

const workflowEvidence = z.object({
  workflow: z.object({
    input: z.unknown(),
    source_kind: z.string(),
    attempt: z.number().int().nonnegative(),
    unrecorded_nodes: z.array(z.string()),
    trace_truncated: z.boolean(),
  }),
});
const sources: Record<string, string> = {
  HTTP: "HTTP 入口",
  WEBSOCKET: "WebSocket 入口",
  KAFKA: "Kafka 入口",
  SCHEDULE: "定时任务",
  REPROCESS: "重新处理",
  UNKNOWN: "未记录",
};

export function WorkflowRunTrace({
  run,
  trace,
}: {
  run: z.infer<typeof runSchema>;
  trace: unknown;
}) {
  const evidence = workflowEvidence.safeParse(trace).data?.workflow;
  return (
    <div className="node-traces">
      {evidence && (
        <>
          <MetadataList
            items={[
              {
                label: "触发来源",
                value: sources[evidence.source_kind] ?? evidence.source_kind,
              },
              { label: "执行尝试", value: evidence.attempt || "尚未领取" },
            ]}
          />
          <JsonDetails title="入口输入快照" value={evidence.input} />
        </>
      )}
      <NodeTrace value={trace} workflow />
      {evidence?.trace_truncated && (
        <p role="status">本次 Trace 达到记录容量上限，部分节点证据已省略。</p>
      )}
      {!!evidence?.unrecorded_nodes.length && (
        <p>
          固定流程中暂无 Trace 的节点：{evidence.unrecorded_nodes.join("、")}
        </p>
      )}
      <RunResult evidence={run} />
    </div>
  );
}
