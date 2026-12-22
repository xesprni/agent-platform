/** 特征草稿的纯更新；改名保留已有约束，不靠表单重新构造高级 schema。 */
import type {
  JsonObject,
  PolicyBundle,
  PolicyNode,
} from "../../../api/contracts";
import type { FeatureDefinition } from "../../../api/featureContracts";
import { listOutputType } from "./listLookupDraft";
export function reconcileFeatureNames(
  previousNames: string[],
  nextNames: string[],
  features: Record<string, FeatureDefinition>,
): Record<string, FeatureDefinition> {
  const removed = previousNames.filter((name) => !nextNames.includes(name));
  const added = nextNames.filter((name) => !previousNames.includes(name));
  const next = { ...features };
  if (removed.length === 1 && added.length === 1 && next[removed[0]])
    next[added[0]] = next[removed[0]];
  for (const name of removed) delete next[name];
  return next;
}

/** 新增特征绑定时带入最小输入类型与单位，已有约束保留供明确冲突处理。 */
export function inferFeatureInputs(
  bundle: PolicyBundle,
  node: PolicyNode,
  bindings: Record<string, string>,
): JsonObject {
  const schema = node.config.input_schema ?? {};
  if (node.kind === "data" || (schema.type && schema.type !== "object"))
    return schema;
  const rawProperties = schema.properties;
  if (
    rawProperties !== undefined &&
    (!rawProperties ||
      typeof rawProperties !== "object" ||
      Array.isArray(rawProperties))
  )
    return schema;
  const properties: JsonObject = { ...rawProperties };
  for (const [name, path] of Object.entries(bindings)) {
    if (Object.hasOwn(properties, name)) continue;
    const parts = path.split(".");
    if (parts.length < 3 || parts[0] !== "nodes") continue;
    const source = bundle.graph.nodes.find((item) => item.id === parts[1]);
    if (source?.kind === "list_lookup" && node.kind !== "feature") {
      const binding = bundle.list_bindings?.[source.config.list_ref ?? ""];
      const type = binding && listOutputType(binding, parts.slice(2));
      if (type) properties[name] = type;
      continue;
    }
    if (parts.length !== 3) continue;
    const definition =
      source?.kind === "data"
        ? bundle.operations[source.config.operation_ref ?? ""]?.features?.[
            parts[2]
          ]
        : source?.config.features?.[parts[2]];
    if (definition && typeof definition.value_schema.type === "string")
      properties[name] = {
        type:
          definition.missing === "allow_null"
            ? [definition.value_schema.type, "null"]
            : definition.value_schema.type,
        "x-feature-unit": definition.unit,
      };
  }
  return { ...schema, type: "object", properties };
}
