/** 提取上游输出、按声明枚举字段，并生成不冲突的本地输入名称。 */
import {
  jsonObject,
  type JsonObject,
  type PolicyBundle,
  type PolicyNode,
} from "../../../api/contracts";
import { bindingDependencies } from "../graphAdapter";
import { inferFeatureInputs } from "./featureContractDraft";

const identifier = /^[A-Za-z_][A-Za-z0-9_]*$/;

export function sourceFields(schema: JsonObject, prefix = ""): string[] {
  const properties = jsonObject.safeParse(schema.properties).data ?? {};
  return Object.entries(properties).flatMap(([name, value]) => {
    // 点和数组下标是运行时路径分隔符；含这些字符的键可通过选择整个输出保留。
    if (!name || /[.[\]]/.test(name)) return [];
    const path = prefix ? `${prefix}.${name}` : name;
    const child = jsonObject.safeParse(value).data;
    return [path, ...(child ? sourceFields(child, path) : [])];
  });
}

/** 选择源不能反向绑定到自身或下游。汇合关系本身也是后端编译依赖。 */
function descendants(
  graph: PolicyBundle["graph"],
  current: string,
): Set<string> {
  const next = new Map(graph.nodes.map(({ id }) => [id, new Set<string>()]));
  for (const { source, target } of [
    ...graph.edges,
    ...bindingDependencies(graph),
  ]) {
    next.get(source)?.add(target);
  }
  for (const { id, config } of graph.nodes) {
    if (config.merge) next.get(config.merge.branch_ref)?.add(id);
  }
  const visited = new Set([current]);
  for (const id of visited) {
    for (const target of next.get(id) ?? []) visited.add(target);
  }
  return visited;
}

/** 规则集只列出已连接的上游。普通顺序流程可直接选取其他来源，匹配后自动生成依赖。 */
export function inputSources(
  bundle: PolicyBundle,
  node: PolicyNode,
  includeUnconnected = false,
) {
  const upstream = new Set([
    ...bundle.graph.edges
      .filter((edge) => edge.target === node.id)
      .map((edge) => edge.source),
    ...Object.values(node.bindings)
      .filter((path) => path.startsWith("nodes."))
      .map((path) => path.split(".")[1]),
    node.config.inherit_input_from,
  ]);
  const blocked = descendants(bundle.graph, node.id);
  // 存在互斥分支时仅推荐已连接的来源，避免把另一条路径的输出推荐给当前节点。
  const allowNew =
    includeUnconnected &&
    node.kind !== "context" &&
    !bundle.graph.nodes.some(
      ({ id, kind }) =>
        id !== node.id && (kind === "branch" || kind === "merge"),
    );
  return bundle.graph.nodes
    .filter(
      (source) =>
        !blocked.has(source.id) &&
        source.kind !== "output" &&
        source.kind !== "list_lookup" &&
        (upstream.has(source.id) || allowNew),
    )
    .map((source) => {
      const operation =
        source.kind === "data"
          ? bundle.operations[source.config.operation_ref ?? ""]
          : undefined;
      const declarations =
        operation?.output_schema ?? source.config.output_schema ?? {};
      const features = operation?.features ?? source.config.features ?? {};
      const featureOutput = Object.keys(features).length > 0;
      const outputNames = new Set([
        ...Object.keys(operation?.outputs ?? {}),
        ...Object.keys(features),
        ...(source.kind === "aggregate"
          ? Object.keys(source.config.expressions ?? {})
          : []),
        ...(source.kind === "merge"
          ? Object.keys(source.config.merge?.cases[0]?.bindings ?? {})
          : []),
        ...(["context", "branch"].includes(source.kind)
          ? Object.keys(source.bindings)
          : []),
      ]);
      const root = `nodes.${source.id}`;
      const inferred = inferFeatureInputs(
        bundle,
        { ...node, config: { ...node.config, input_schema: {} } },
        Object.fromEntries(
          [...outputNames]
            .filter((name) => identifier.test(name))
            .map((name) => [name, `${root}.${name}`]),
        ),
      );
      const declaredProperties =
        jsonObject.safeParse(declarations.properties).data ?? {};
      const inferredProperties =
        jsonObject.safeParse(inferred.properties).data ?? {};
      const properties = {
        ...Object.fromEntries([...outputNames].map((name) => [name, {}])),
        ...inferredProperties,
        ...declaredProperties,
      };
      const fieldPaths = sourceFields({ properties });
      const schema = Object.keys(declarations).length
        ? declarations
        : Object.keys(properties).length
          ? { type: "object", properties }
          : {};
      return {
        id: source.id,
        name: source.config.display_name || source.id,
        root,
        schema,
        fields: featureOutput
          ? fieldPaths.filter((name) => Object.hasOwn(features, name))
          : fieldPaths,
        wholeOutput: !featureOutput,
      };
    });
}

export function nextInputName(
  bindings: PolicyNode["bindings"],
  source: string,
  field?: string,
) {
  const safeName = (value: string) => value.replace(/[^A-Za-z0-9_]/g, "_");
  const from = safeName(source);
  const suggested = safeName(field?.split(".").at(-1) ?? source);
  const base = identifier.test(suggested) ? suggested : `_${suggested}`;
  if (!Object.hasOwn(bindings, base)) return base;
  const prefixed = `${from}_${base}`;
  const unique = identifier.test(prefixed) ? prefixed : `_${prefixed}`;
  let name = unique;
  for (let suffix = 2; Object.hasOwn(bindings, name); suffix++)
    name = `${unique}_${suffix}`;
  return name;
}
