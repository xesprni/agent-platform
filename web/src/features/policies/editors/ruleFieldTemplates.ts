import { jsonObject, type JsonObject } from "../../../api/contracts";

/** 仅为节点内创建的单表、首条命中规则提供字段模板，不推断表达式的值类型。 */
export function ruleOutputTemplate(rule: JsonObject | undefined) {
  if (!Array.isArray(rule?.nodes) || rule.nodes.length !== 3) return;
  const [input, table, output] = rule.nodes.map(
    (item) => jsonObject.safeParse(item).data,
  );
  if (
    input?.type !== "inputNode" ||
    table?.type !== "decisionTableNode" ||
    output?.type !== "outputNode"
  )
    return;
  const edges = Array.isArray(rule.edges)
    ? rule.edges.map((item) => jsonObject.safeParse(item).data)
    : [];
  if (
    edges.length !== 2 ||
    !edges.some(
      (edge) =>
        edge && edge.sourceId === input.id && edge.targetId === table.id,
    ) ||
    !edges.some(
      (edge) =>
        edge && edge.sourceId === table.id && edge.targetId === output.id,
    )
  )
    return;
  const content = jsonObject.safeParse(table.content).data;
  if (
    content?.hitPolicy !== "first" ||
    content.outputPath ||
    content.passThrough ||
    content.executionMode === "loop" ||
    !Array.isArray(content.outputs) ||
    !content.outputs.length
  )
    return;
  const fields: string[] = [];
  for (const column of content.outputs) {
    const field = jsonObject.safeParse(column).data?.field;
    if (typeof field !== "string" || !/^[a-zA-Z_]\w*$/.test(field)) return;
    fields.push(field);
  }
  return {
    type: "object",
    properties: Object.fromEntries(fields.map((name) => [name, {}])),
  };
}

/** 仅生成本地调试样例，不把占位值写进真实输入。 */
export function ruleInputExample(fields: string[], schema?: JsonObject | null) {
  const properties = jsonObject.safeParse(schema?.properties).data;
  function example(key: string) {
    switch (jsonObject.safeParse(properties?.[key]).data?.type) {
      case "number":
      case "integer":
        return 0;
      case "boolean":
        return false;
      case "array":
        return [];
      case "object":
        return {};
      default:
        return "";
    }
  }
  return JSON.stringify(
    Object.fromEntries(fields.map((key) => [key, example(key)])),
    null,
    2,
  );
}
