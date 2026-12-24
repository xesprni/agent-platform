import { DebugOnly } from "../../components/DebugMode";
/** 节点证据先校验结构再投影；未知字段和引擎原始 trace 始终可展开。 */
import { Link } from "react-router-dom";
import { useState } from "react";
import { z } from "zod";
import { ControlFlowEvidence } from "./ControlFlowEvidence";
import { LlmEvidence } from "./LlmEvidence";
import { FeatureEvidence } from "./FeatureEvidence";
import {
  Button,
  DataTable,
  JsonDetails,
  MetadataList,
  Status,
  Field,
  Select,
} from "../../components/ui";
const traceSchema = z.object({ trace: z.array(z.unknown()) });
const nodeSchema = z.object({
  node_id: z.string(),
  node_kind: z.string().optional(),
  input: z.unknown().optional(),
  output: z.unknown().optional(),
  status: z.string(),
  elapsed_ms: z.number().nonnegative().optional(),
  evidence_key: z.string().nullable().optional(),
  error_code: z.string().nullable().optional(),
  field_evidence: z.unknown().optional(),
  control_flow: z.unknown().optional(),
  llm_evidence: z.unknown().optional(),
});
const childRunSchema = z.object({
  run_id: z.string().uuid(),
  result: z.unknown(),
});
type NodeRecord = z.infer<typeof nodeSchema>;

function WorkflowNodeLog({
  entries,
  active,
  onSelect,
}: {
  entries: (NodeRecord | undefined)[];
  active: number;
  onSelect: (index: number) => void;
}) {
  const faults = new Set(["MISSING", "STALE", "ERROR"]);
  let finished = 0;
  let skipped = 0;
  let abnormal = 0;
  let slowest: { nodeId: string; milliseconds: number } | undefined;
  for (const node of entries) {
    if (!node) continue;
    if (node.status === "OK") finished++;
    if (node.status === "SKIPPED") skipped++;
    if (faults.has(node.status)) abnormal++;
    if (
      node.status !== "SKIPPED" &&
      node.elapsed_ms !== undefined &&
      (!slowest || node.elapsed_ms > slowest.milliseconds)
    )
      slowest = { nodeId: node.node_id, milliseconds: node.elapsed_ms };
  }
  return (
    <>
      <MetadataList
        items={[
          { label: "节点记录", value: entries.length },
          { label: "成功节点", value: finished },
          { label: "跳过节点", value: skipped },
          { label: "异常节点", value: abnormal },
          {
            label: "最耗时节点",
            value: slowest
              ? `${slowest.nodeId} · ${slowest.milliseconds} ms`
              : "未记录",
          },
        ]}
      />
      <DataTable label="逐节点运行日志">
        <thead>
          <tr>
            <th>节点</th>
            <th>状态</th>
            <th>耗时</th>
            <DebugOnly>
              <th>错误码</th>
            </DebugOnly>
          </tr>
        </thead>
        <tbody>
          {entries.map((node, index) => (
            <tr key={index}>
              <td>
                <Button
                  variant="quiet"
                  aria-pressed={active === index}
                  onClick={() => onSelect(index)}
                >
                  {node?.node_id ?? `节点记录 ${index + 1}`}
                </Button>
              </td>
              <td>{node ? <Status value={node.status} /> : "未知"}</td>
              <td>
                {node?.elapsed_ms === undefined ? "—" : `${node.elapsed_ms} ms`}
              </td>
              <DebugOnly>
                <td>{node?.error_code || "—"}</td>
              </DebugOnly>
            </tr>
          ))}
        </tbody>
      </DataTable>
    </>
  );
}

export function NodeTrace({
  value,
  workflow = false,
}: {
  value: unknown;
  workflow?: boolean;
}) {
  const [selected, setSelected] = useState(0);
  const parsed = traceSchema.safeParse(value);
  if (!parsed.success)
    return <JsonDetails title="原始节点证据（结构未识别）" value={value} />;
  if (parsed.data.trace.length === 0)
    return <p className="empty">此运行尚无节点证据。</p>;
  const entries = parsed.data.trace.map(
    (entry) => nodeSchema.safeParse(entry).data,
  );
  const active = Math.min(selected, entries.length - 1);
  return (
    <div className="node-traces">
      {workflow ? (
        <WorkflowNodeLog
          entries={entries}
          active={active}
          onSelect={setSelected}
        />
      ) : (
        <Field label="选择节点证据">
          <Select
            value={String(active)}
            onChange={(event) => setSelected(Number(event.target.value))}
          >
            {entries.map((node, index) => (
              <option key={index} value={index}>
                {node
                  ? `${node.node_id} · ${node.status}`
                  : `节点记录 ${index + 1}（结构未识别）`}
              </option>
            ))}
          </Select>
        </Field>
      )}
      {parsed.data.trace.map((entry, index) => {
        if (index !== active) return null;
        const node = entries[index];
        if (!node)
          return (
            <JsonDetails
              key={index}
              title={`节点记录 ${index + 1}（结构未识别）`}
              value={entry}
            />
          );
        return (
          <section
            className="node-trace"
            key={`${node.node_id}-${index}`}
            aria-label={`节点 ${node.node_id}`}
          >
            <div className="toolbar">
              <h3>{node.node_id}</h3>
              <Status value={node.status} />
            </div>
            {(() => {
              const child = childRunSchema.safeParse(node.output);
              return child.success ? (
                <p>
                  <Link to={`/runs/${child.data.run_id}`}>
                    查看内部步骤执行追踪
                  </Link>
                </p>
              ) : null;
            })()}
            <MetadataList
              items={[
                {
                  label: "耗时",
                  value:
                    node.elapsed_ms === undefined
                      ? "未提供"
                      : `${node.elapsed_ms} ms`,
                },
                {
                  label: "证据标识",
                  value: node.evidence_key ?? "未关联",
                },
                ...(node.error_code
                  ? [{ label: "错误码", value: node.error_code }]
                  : []),
              ]}
            />
            {node.input !== undefined && (
              <JsonDetails title="节点输入" value={node.input} />
            )}
            <JsonDetails title="节点输出" value={node.output} />
            <LlmEvidence value={node.llm_evidence} />
            <ControlFlowEvidence value={node.control_flow} />
            {!["tool", "agent", "policy"].includes(node.node_kind ?? "") && (
              <FeatureEvidence
                value={node.field_evidence}
                hasSourceSnapshot={Boolean(node.evidence_key)}
              />
            )}
            <JsonDetails title="输出与引擎证据" value={entry} />
          </section>
        );
      })}
      <JsonDetails title="完整节点记录" value={value} />
    </div>
  );
}
