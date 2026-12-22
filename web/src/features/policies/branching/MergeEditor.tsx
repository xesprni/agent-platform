/** 每条互斥路径独立映射到统一结果字段，选择建议只来自该路径或公共上游。 */
import type { PolicyBundle, PolicyNode } from "../../../api/contracts";
import { Field, Select } from "../../../components/ui";
import { MappingEditor } from "../editors/MappingEditor";
import { mergeSourceNodes, selectMergeBranch } from "./draft";
import "./branching.css";

class BranchViewLimits {
  static readonly maxSchemaDepth = 8;
}

function schemaPaths(value: unknown, prefix: string, depth = 0): string[] {
  if (
    !value ||
    typeof value !== "object" ||
    Array.isArray(value) ||
    depth >= BranchViewLimits.maxSchemaDepth
  )
    return [];
  const properties = "properties" in value ? value.properties : undefined;
  if (
    !properties ||
    typeof properties !== "object" ||
    Array.isArray(properties)
  )
    return [];
  return Object.entries(properties).flatMap(([key, child]) => {
    const path = `${prefix}.${key}`;
    return [path, ...schemaPaths(child, path, depth + 1)];
  });
}
function sourceSuggestions(
  bundle: PolicyBundle,
  nodes: PolicyNode[],
): string[] {
  const paths = schemaPaths(bundle.input_schema, "request");
  for (const node of nodes) {
    const prefix = `nodes.${node.id}`;
    paths.push(prefix, ...schemaPaths(node.config.output_schema, prefix));
    let named = Object.keys(node.bindings);
    if (node.kind === "data")
      named = Object.keys(
        bundle.operations[node.config.operation_ref ?? ""]?.outputs ?? {},
      );
    if (node.kind === "aggregate" || node.kind === "feature")
      named = Object.keys(node.config.expressions ?? {});
    if (node.kind === "merge")
      named = Object.keys(node.config.merge?.cases[0]?.bindings ?? {});
    paths.push(...named.map((field) => `${prefix}.${field}`));
    if (node.kind === "list_lookup")
      paths.push(`${prefix}.matched`, `${prefix}.values`);
  }
  return [...new Set(paths)];
}

export function MergeEditor({
  node,
  bundle,
  disabled,
  onChange,
}: {
  node: PolicyNode;
  bundle: PolicyBundle;
  disabled: boolean;
  onChange: (bundle: PolicyBundle) => void;
}) {
  const merge = node.config.merge;
  const branch = bundle.graph.nodes.find(
    (item) => item.id === merge?.branch_ref,
  );
  return (
    <section className="policy-branch-editor" aria-label="分支汇合配置">
      <p className="muted">
        仅读取所选路径的字段，其他路径不会被读取。所有路径应提供相同结果字段，并符合节点输出类型。
      </p>
      <Field label="对应条件分支">
        <Select
          disabled={disabled}
          value={merge?.branch_ref ?? ""}
          onChange={(event) =>
            onChange(selectMergeBranch(bundle, node, event.target.value))
          }
        >
          <option value="">选择要汇合的条件分支</option>
          {merge?.branch_ref &&
            !bundle.graph.nodes.some(
              (item) => item.kind === "branch" && item.id === merge.branch_ref,
            ) && (
              <option value={merge.branch_ref}>
                {merge.branch_ref}（分支不存在）
              </option>
            )}
          {bundle.graph.nodes
            .filter((item) => item.kind === "branch")
            .map((item) => (
              <option key={item.id} value={item.id}>
                {item.id}
              </option>
            ))}
        </Select>
      </Field>
      {merge?.cases.map((entry) => {
        const condition = branch?.config.branch?.cases.find(
          (item) => item.id === entry.case_id,
        );
        const label =
          condition?.label ??
          (branch?.config.branch?.default_case.id === entry.case_id
            ? branch.config.branch.default_case.label
            : entry.case_id);
        return (
          <section
            key={entry.case_id}
            className="policy-branch-case"
            aria-label={`汇合路径 ${label}`}
          >
            <MappingEditor
              label={`${label}结果映射`}
              value={entry.bindings}
              valueLabel="来源路径"
              disabled={disabled}
              placeholder="nodes.result.decision"
              suggestions={sourceSuggestions(
                bundle,
                mergeSourceNodes(
                  bundle.graph,
                  node.id,
                  merge.branch_ref,
                  entry.case_id,
                ),
              )}
              onChange={(bindings) =>
                onChange({
                  ...bundle,
                  graph: {
                    ...bundle.graph,
                    nodes: bundle.graph.nodes.map((item) =>
                      item.id !== node.id
                        ? item
                        : {
                            ...item,
                            config: {
                              ...item.config,
                              merge: {
                                ...merge,
                                cases: merge.cases.map((candidate) =>
                                  candidate.case_id === entry.case_id
                                    ? { ...candidate, bindings }
                                    : candidate,
                                ),
                              },
                            },
                          },
                    ),
                  },
                })
              }
            />
          </section>
        );
      })}
    </section>
  );
}
