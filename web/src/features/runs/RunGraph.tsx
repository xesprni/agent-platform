/** 只读运行图从独立授权接口读取固定快照；节点状态仅取同一运行的 trace。 */
import { useCallback, useId, useMemo, useState } from "react";
import { z } from "zod";
import { api } from "../../api/client";
import { bundleSchema } from "../../api/contracts";
import {
  Button,
  JsonDetails,
  Loading,
  MetadataList,
  Status,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { NodeTrace } from "./NodeTrace";
import { layoutRunGraph, RunGraphDimensions } from "./graphLayout";
import "./run-graph.css";

const graphEvidenceSchema = z.object({
  run_id: z.string(),
  graph: bundleSchema.shape.graph.nullable(),
  bundle_digest: z.string(),
  policy_version: z.number().nullable(),
  candidate_revision: z.number().nullable(),
});
const traceSchema = z.object({ trace: z.array(z.unknown()) });
const nodeTraceSchema = z.object({ node_id: z.string(), status: z.string() });
const kindLabels: Record<string, string> = {
  context: "上下文",
  data: "数据操作",
  knowledge: "知识库检索",
  feature: "特征",
  llm: "LLM 模型",
  tool: "工具调用",
  policy: "策略调用",
  agent: "Agent",
  ruleset: "规则集",
  list_lookup: "名单查询",
  aggregate: "聚合",
  branch: "条件分支",
  merge: "分支汇合",
  output: "输出",
};

export function RunGraph({ runId, trace }: { runId: string; trace: unknown }) {
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(`/runs/${runId}/graph`, graphEvidenceSchema, { signal }),
      [runId],
    ),
  );
  const [selected, setSelected] = useState("");
  const markerId = useId().replaceAll(":", "");
  const graph = query.data?.graph;
  const layout = useMemo(() => (graph ? layoutRunGraph(graph) : null), [graph]);
  const entries = useMemo(() => {
    const parsed = traceSchema.safeParse(trace);
    const records = new Map<string, { status: string; value: unknown }>();
    for (const value of parsed.success ? parsed.data.trace : []) {
      const node = nodeTraceSchema.safeParse(value);
      if (node.success)
        records.set(node.data.node_id, { status: node.data.status, value });
    }
    return records;
  }, [trace]);
  const positions = useMemo(
    () => new Map(layout?.nodes.map((node) => [node.id, node]) ?? []),
    [layout],
  );
  const activeNode = layout?.nodes.find((node) => node.id === selected);
  const size = RunGraphDimensions;
  return (
    <section aria-label="运行固定策略图">
      <Loading {...query} retry={query.reload} />
      {!query.loading && !query.error && query.data && (
        <>
          <MetadataList
            items={[
              {
                label: "固定策略版本",
                value: query.data.policy_version ?? "候选模拟 / 回放",
              },
              {
                label: "候选修订",
                value: query.data.candidate_revision ?? "不适用",
              },
              { label: "内容摘要", value: query.data.bundle_digest },
            ]}
          />
          {!graph && <p className="muted">此运行未保存业务策略图。</p>}
          {graph && layout && !layout.valid && (
            <>
              <p role="alert">
                历史图存在无效依赖，无法绘制执行顺序；原始证据仍可查看。
              </p>
              <JsonDetails title="固定图原文" value={graph} />
            </>
          )}
          {graph && layout?.valid && (
            <>
              <p className="muted">
                此图固定于运行接受时。选择节点查看证据；横向滚动可查看完整依赖。
              </p>
              <div
                className="run-graph-scroll"
                tabIndex={0}
                aria-label="策略依赖图，可横向滚动"
              >
                <div
                  className="run-graph-stage"
                  style={{ width: layout.width, height: layout.height }}
                >
                  <svg
                    aria-hidden="true"
                    width={layout.width}
                    height={layout.height}
                    className="run-graph-lines"
                  >
                    <defs>
                      <marker
                        id={markerId}
                        viewBox="0 0 10 10"
                        refX="9"
                        refY="5"
                        markerWidth="6"
                        markerHeight="6"
                        orient="auto-start-reverse"
                      >
                        <path d="M 0 0 L 10 5 L 0 10 z" />
                      </marker>
                    </defs>
                    {layout.edges.map((edge, index) => {
                      const source = positions.get(edge.source);
                      const target = positions.get(edge.target);
                      if (!source || !target) return null;
                      const x = source.x + size.nodeWidth;
                      const y =
                        source.y +
                        size.nodeHeight / 2 +
                        (edge.label ? (index % 2 ? 12 : -12) : 0);
                      const targetY = target.y + size.nodeHeight / 2;
                      const mid = (x + target.x) / 2;
                      return (
                        <g key={JSON.stringify(edge)}>
                          <path
                            className="run-graph-edge"
                            markerEnd={`url(#${markerId})`}
                            d={`M ${x} ${y} C ${mid} ${y}, ${mid} ${targetY}, ${target.x} ${targetY}`}
                          />
                          {edge.label && (
                            <text
                              className="run-graph-edge-label"
                              x={mid}
                              y={(y + targetY) / 2 - 6}
                              textAnchor="middle"
                            >
                              {edge.label}
                            </text>
                          )}
                        </g>
                      );
                    })}
                  </svg>
                  {layout.nodes.map((node) => (
                    <Button
                      key={node.id}
                      className="run-graph-node"
                      style={{
                        left: node.x,
                        top: node.y,
                        width: size.nodeWidth,
                        height: size.nodeHeight,
                      }}
                      aria-pressed={selected === node.id}
                      onClick={() => setSelected(node.id)}
                      aria-label={`查看节点 ${node.id} 的执行证据`}
                    >
                      <strong>{node.id}</strong>
                      <span>{kindLabels[node.kind] ?? node.kind}</span>
                      {entries.has(node.id) ? (
                        <Status value={entries.get(node.id)?.status ?? ""} />
                      ) : (
                        <span className="muted">暂无执行证据</span>
                      )}
                    </Button>
                  ))}
                </div>
              </div>
              {activeNode && (
                <div className="run-graph-selected">
                  <h3>节点 {activeNode.id} 的执行证据</h3>
                  {entries.has(activeNode.id) ? (
                    <NodeTrace
                      value={{ trace: [entries.get(activeNode.id)?.value] }}
                    />
                  ) : (
                    <p>此节点没有已记录的 trace，不能推断执行成功。</p>
                  )}
                  <JsonDetails
                    title="固定节点配置"
                    value={graph.nodes.find(
                      (node) => node.id === activeNode.id,
                    )}
                  />
                </div>
              )}
            </>
          )}
        </>
      )}
    </section>
  );
}
