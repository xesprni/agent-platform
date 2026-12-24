import { expect, it } from "vitest";
import {
  fromEditorGraph,
  toEditorGraph,
  sameGraphStructure,
} from "./graphAdapter";
import { bundleSchema, type PolicyBundle } from "../../api/contracts";
import { emptyBundle } from "./api";
it("业务图通过编辑器往返后保留规则引用、质量与绑定", () => {
  const graph: PolicyBundle["graph"] = {
    nodes: [
      {
        id: "review",
        kind: "ruleset",
        config: { rule_ref: "review.json", quality: { required: true } },
        bindings: { amount: "request.amount" },
      },
      {
        id: "result",
        kind: "output",
        config: {},
        bindings: { decision: "nodes.review.decision" },
      },
    ],
    edges: [{ source: "review", target: "result" }],
  };
  expect(fromEditorGraph(toEditorGraph(graph))).toEqual(graph);
});
it("拒绝将原生 JDM 节点混入业务 DAG", () => {
  expect(() =>
    fromEditorGraph({
      nodes: [
        {
          id: "x",
          name: "x",
          type: "expressionNode",
          position: { x: 0, y: 0 },
          content: {},
        },
      ],
      edges: [],
    }),
  ).toThrow("业务画布只支持平台节点");
});
it("绑定依赖可视化但不写成控制边，多字段只生成一条边", () => {
  const graph: PolicyBundle["graph"] = {
    nodes: [
      {
        id: "source",
        kind: "data",
        config: { operation_ref: "query" },
        bindings: {},
      },
      {
        id: "target",
        kind: "output",
        config: {},
        bindings: {
          amount: "nodes.source.amount",
          count: "nodes.source.count",
        },
      },
    ],
    edges: [],
  };
  const editor = toEditorGraph(graph);
  expect(editor.edges).toHaveLength(1);
  expect(editor.edges[0].name).toContain("amount、count");
  expect(fromEditorGraph(editor)).toEqual(graph);
  const removed = { ...editor, edges: [] };
  const changed = fromEditorGraph(removed, graph);
  expect(changed.nodes[1].bindings).toEqual({});
  expect(toEditorGraph(changed).edges).toEqual([]);
});
it("默认request到output组合线删除后，保存正文及重载不会恢复字段依赖", () => {
  const original = emptyBundle();
  const editor = toEditorGraph(original.graph);
  expect(editor.edges).toHaveLength(1);
  const changed = fromEditorGraph({ ...editor, edges: [] }, original.graph);
  const saved = bundleSchema.parse(
    JSON.parse(JSON.stringify({ ...original, graph: changed })),
  );
  expect(saved.graph.edges).toEqual([]);
  expect(
    saved.graph.nodes.find((node) => node.id === "output")?.bindings,
  ).toEqual({});
  expect(toEditorGraph(saved.graph).edges).toEqual([]);
  expect(
    original.graph.nodes.find((node) => node.id === "output")?.bindings,
  ).toEqual({
    result: "nodes.request",
  });
});

it("删除组合线只清理对应来源的字段，保留其它依赖与高级属性", () => {
  const graph: PolicyBundle["graph"] = {
    nodes: [
      { id: "request", kind: "context", config: {}, bindings: {} },
      { id: "request_extra", kind: "context", config: {}, bindings: {} },
      {
        id: "output",
        kind: "output",
        config: { extension: { keep: true } },
        annotation: "保留节点扩展",
        bindings: {
          result: "nodes.request",
          amount: "nodes.request.amount",
          other: "nodes.request_extra.result",
          direct: "request.business_id",
        },
      },
    ],
    edges: [
      { source: "request", target: "output", note: "删除此控制依赖" },
      { source: "request_extra", target: "output", note: "保留" },
    ],
    extra: { keep: true },
  };
  const editor = toEditorGraph(graph);
  const changed = fromEditorGraph(
    {
      ...editor,
      edges: editor.edges.filter((edge) => edge.sourceId !== "request"),
    },
    graph,
  );
  expect(changed.nodes[2]).toEqual({
    ...graph.nodes[2],
    bindings: {
      other: "nodes.request_extra.result",
      direct: "request.business_id",
    },
  });
  expect(changed.edges).toEqual([
    { source: "request_extra", target: "output", note: "保留" },
  ]);
  expect(changed.extra).toEqual({ keep: true });
  expect(toEditorGraph(changed).edges.map((edge) => edge.sourceId)).toEqual([
    "request_extra",
  ]);
});

it("同次节点内容编辑新增或改写的绑定不能被缺少旧连线误删", () => {
  const original = emptyBundle().graph;
  const editor = toEditorGraph(original);
  editor.nodes[1].content = {
    kind: "output",
    config: {
      config: {},
      bindings: {
        result: "nodes.another.result",
        direct: "request.business_id",
      },
    },
  };
  const changed = fromEditorGraph({ ...editor, edges: [] }, original);
  expect(changed.nodes[1].bindings).toEqual({
    result: "nodes.another.result",
    direct: "request.business_id",
  });
  const withoutBindings = {
    ...original,
    nodes: original.nodes.map((node) => ({ ...node, bindings: {} })),
    edges: [],
  };
  const added = toEditorGraph(withoutBindings);
  added.nodes[1].content = {
    kind: "output",
    config: { config: {}, bindings: { result: "nodes.request" } },
  };
  expect(fromEditorGraph(added, withoutBindings).nodes[1].bindings).toEqual({
    result: "nodes.request",
  });
});

it("同来源新写绑定保留，删除只清理字段名和路径均未改变的旧绑定", () => {
  const seed = emptyBundle().graph;
  const original = {
    ...seed,
    nodes: seed.nodes.map((node) =>
      node.id === "output"
        ? {
            ...node,
            bindings: {
              result: "nodes.request.old",
              obsolete: "nodes.request.old",
            },
          }
        : node,
    ),
  };
  const editor = toEditorGraph(original);
  editor.nodes[1].content = {
    kind: "output",
    config: {
      config: {},
      bindings: {
        result: "nodes.request.new",
        fresh: "nodes.request.new",
        obsolete: "nodes.request.old",
      },
    },
  };
  expect(
    fromEditorGraph({ ...editor, edges: [] }, original).nodes[1].bindings,
  ).toEqual({ result: "nodes.request.new", fresh: "nodes.request.new" });

  const controlOnly = {
    ...seed,
    nodes: seed.nodes.map((node) => ({ ...node, bindings: {} })),
  };
  const added = toEditorGraph(controlOnly);
  added.nodes[1].content = {
    kind: "output",
    config: { config: {}, bindings: { result: "nodes.request.new" } },
  };
  expect(
    fromEditorGraph({ ...added, edges: [] }, controlOnly).nodes[1].bindings,
  ).toEqual({ result: "nodes.request.new" });
});
it("切换属性保留本地坐标以及高级扩展字段；显式控制依赖保持独立", () => {
  const graph: PolicyBundle["graph"] = {
    nodes: [
      {
        id: "input",
        kind: "context",
        config: { extension: { a: 1 } },
        bindings: {},
        annotation: "保留",
      },
      {
        id: "output",
        kind: "output",
        config: {},
        bindings: { result: "nodes.input" },
      },
    ],
    edges: [{ source: "input", target: "output", note: "控制" }],
    extra: { preserve: true },
  };
  const editor = toEditorGraph(graph);
  editor.nodes[0].position = { x: 501, y: 302 };
  expect(toEditorGraph(graph, editor).nodes[0].position).toEqual({
    x: 501,
    y: 302,
  });
  expect(editor.edges).toHaveLength(1);
  expect(fromEditorGraph(editor, graph)).toEqual(graph);
});

it("output在数组第二位时仍按真实DAG排到ruleset右侧，独立取数分行", () => {
  const graph: PolicyBundle["graph"] = {
    nodes: [
      { id: "request", kind: "context", config: {}, bindings: {} },
      {
        id: "output",
        kind: "output",
        config: {},
        bindings: { result: "nodes.ruleset.decision" },
      },
      {
        id: "profile",
        kind: "data",
        config: {},
        bindings: { id: "nodes.request.id" },
      },
      {
        id: "recharge",
        kind: "data",
        config: {},
        bindings: { id: "nodes.request.id" },
      },
      {
        id: "ruleset",
        kind: "ruleset",
        config: {},
        bindings: { profile: "nodes.profile", recharge: "nodes.recharge" },
      },
    ],
    edges: [
      { source: "request", target: "profile" },
      { source: "ruleset", target: "output" },
    ],
  };
  const before = structuredClone(graph);
  const editor = toEditorGraph(graph);
  const positions = new Map(
    editor.nodes.map((node) => [node.id, node.position]),
  );
  for (const edge of editor.edges) {
    expect(positions.get(edge.targetId)?.x).toBeGreaterThan(
      positions.get(edge.sourceId)?.x ?? Infinity,
    );
  }
  expect(positions.get("profile")?.x).toBe(positions.get("recharge")?.x);
  expect(positions.get("profile")?.y).not.toBe(positions.get("recharge")?.y);
  expect(editor.nodes.map((node) => node.id)).toEqual(
    graph.nodes.map((node) => node.id),
  );
  expect(fromEditorGraph(editor, graph)).toEqual(before);
  expect(graph).toEqual(before);

  editor.nodes[1].position = { x: 901, y: 402 };
  expect(toEditorGraph(graph, editor).nodes[1].position).toEqual({
    x: 901,
    y: 402,
  });
});

it("待校验的循环/缺失端点保持可查看且不丢失原依赖", () => {
  const graph: PolicyBundle["graph"] = {
    nodes: [
      { id: "first", kind: "ruleset", config: {}, bindings: {} },
      { id: "second", kind: "ruleset", config: {}, bindings: {} },
    ],
    edges: [
      { source: "first", target: "second" },
      { source: "second", target: "first" },
      { source: "missing", target: "second" },
    ],
  };
  const editor = toEditorGraph(graph);
  expect(
    new Set(editor.nodes.map((node) => JSON.stringify(node.position))).size,
  ).toBe(2);
  expect(fromEditorGraph(editor, graph)).toEqual(graph);
});

it("分支与汇合往返保留版本、出口和逐路径映射", async () => {
  const { branchBundle } = await import("./branching.test-support");
  const graph = branchBundle().graph;
  const view = toEditorGraph(graph);
  expect(
    view.edges.find((edge) => edge.id.startsWith("case:"))?.name,
  ).toContain("分支条件命中");
  expect(fromEditorGraph(view)).toEqual(graph);
  expect(fromEditorGraph(view, graph)).toEqual(graph);
});
it("相同端点的两个出口只删除选中出口，保留另一条及其汇合映射", async () => {
  const { branchBundle } = await import("./branching.test-support");
  const graph = branchBundle().graph;
  graph.edges = graph.edges.map((edge) =>
    edge.source === "eligibility_branch" ? { ...edge, target: "result_merge" } : edge,
  );
  const view = toEditorGraph(graph);
  const edited = fromEditorGraph(
    {
      ...view,
      edges: view.edges.filter(
        (edge) => !edge.id.startsWith("case:eligibility_branch:blocked:"),
      ),
    },
    graph,
  );
  expect(edited.edges.filter((edge) => edge.source === "eligibility_branch")).toEqual([
    {
      source: "eligibility_branch",
      source_case: "continue",
      target: "result_merge",
    },
  ]);
  expect(
    edited.nodes.find((node) => node.kind === "merge")?.config.merge,
  ).toEqual(graph.nodes.find((node) => node.kind === "merge")?.config.merge);
});
it("删除一条汇合数据线只删除该路径绑定", async () => {
  const { branchBundle } = await import("./branching.test-support");
  const graph = branchBundle().graph;
  const merge = graph.nodes.find((node) => node.kind === "merge");
  if (!merge?.config.merge) throw new Error("fixture 缺少汇合");
  merge.config.merge.cases[1].bindings = { decision: "nodes.reject.decision" };
  const view = toEditorGraph(graph);
  const edited = fromEditorGraph(
    {
      ...view,
      edges: view.edges.filter(
        (edge) => edge.id !== "binding:reject:result_merge:blocked",
      ),
    },
    graph,
  );
  expect(
    edited.nodes.find((node) => node.kind === "merge")?.config.merge?.cases[0]
      .bindings,
  ).toEqual({});
  expect(
    edited.nodes.find((node) => node.kind === "merge")?.config.merge?.cases[1]
      .bindings,
  ).toEqual({ decision: "nodes.reject.decision" });
});
it("JDM复制的随机ID和边转为合法节点，区域内部配对和字段引用同步重映射", async () => {
  const { branchBundle } = await import("./branching.test-support");
  const graph = branchBundle().graph;
  const view = toEditorGraph(graph);
  const selection = new Set([
    "eligibility_branch",
    "reject",
    "signals",
    "normal_result",
    "result_merge",
  ]);
  const copies = view.nodes
    .filter((node) => selection.has(node.id))
    .map((node, index) => ({
      ...structuredClone(node),
      id: `123-copy-${index}`,
    }));
  const edited = fromEditorGraph(
    {
      ...view,
      nodes: [...view.nodes, ...copies],
      edges: [
        ...view.edges,
        {
          id: "random-copy-edge",
          sourceId: "123-copy-0",
          targetId: "123-copy-1",
        },
      ],
    },
    graph,
  );
  const copiedBranch = edited.nodes.find((node) => node.id === "branch_1");
  const copiedMerge = edited.nodes.find((node) => node.id === "merge_1");
  expect(copiedBranch?.config.branch).toEqual(
    graph.nodes.find((node) => node.kind === "branch")?.config.branch,
  );
  expect(copiedMerge?.config.merge?.branch_ref).toBe("branch_1");
  expect(copiedMerge?.config.merge?.cases[0].bindings.decision).toBe(
    "nodes.aggregate_1.decision",
  );
  expect(edited.edges).toContainEqual({
    source: "branch_1",
    source_case: "blocked",
    target: "aggregate_1",
  });
  expect(
    edited.nodes.find((node) => node.id === "result_merge")?.config.merge
      ?.branch_ref,
  ).toBe("eligibility_branch");
  expect(edited.nodes.some((node) => node.id.startsWith("123"))).toBe(false);
});
it("不允许从分支节点拖出无出口身份的新控制边", async () => {
  const { branchBundle } = await import("./branching.test-support");
  const graph = branchBundle().graph;
  const view = toEditorGraph(graph);
  expect(() =>
    fromEditorGraph(
      {
        ...view,
        edges: [
          ...view.edges,
          { id: "new", sourceId: "eligibility_branch", targetId: "output" },
        ],
      },
      graph,
    ),
  ).toThrow("选择各出口目标");
});
it("条件出口初始布局预留名称空间并显示命名连线", async () => {
  const { branchBundle } = await import("./branching.test-support");
  const graph = branchBundle().graph;
  const view = toEditorGraph(graph);
  const branch = view.nodes.find((node) => node.id === "eligibility_branch");
  const reject = view.nodes.find((node) => node.id === "reject");
  expect((reject?.position.x ?? 0) - (branch?.position.x ?? 0)).toBe(380);
  expect(
    view.edges.find((edge) => edge.id === "case:eligibility_branch:blocked:reject"),
  ).toMatchObject({ name: "1. 分支条件命中", type: "default" });
});

it("坐标拖动不触发领域转换，复制后的配置与边变化仍可识别", () => {
  const view = toEditorGraph({
    nodes: [
      { id: "a", kind: "context", bindings: {}, config: {} },
      { id: "b", kind: "output", bindings: {}, config: {} },
    ],
    edges: [{ source: "a", target: "b" }],
  });
  const moved = structuredClone(view);
  moved.nodes[0].position.x += 100;
  expect(sameGraphStructure(moved, view)).toBe(true);
  expect(sameGraphStructure({ ...moved, edges: [] }, view)).toBe(false);
  moved.nodes[0].content = {
    kind: "context",
    config: { bindings: { field: "request.amount" } },
  };
  expect(sameGraphStructure(moved, view)).toBe(false);
});
