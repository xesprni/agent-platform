/** 主画布复制、删除和引用重命名必须保留 LLM 精确绑定与上下游路径。 */
import { expect, it } from "vitest";
import { bundleSchema } from "../../../api/contracts";
import { defaultLlmConfig } from "../../../api/llmContracts";
import { toEditorGraph, fromEditorGraph } from "../graphAdapter";
import { renamePolicyNode } from "../branching/draft";
import { normalizeEditorCopies } from "../graphCopies";
import { bindLlmAsset } from "./draft";
it("LLM 复制与重命名保留快照引用，改模型修订只改变目标卡片", () => {
  const llm = defaultLlmConfig();
  llm.model_ref = "model_m_r1";
  llm.model_id = "model";
  llm.skills = ["skill_s_r1"];
  llm.tools.builtin = ["policy.read"];
  const bundle = bundleSchema.parse({
    schema_version: 2,
    graph: {
      nodes: [
        {
          id: "call",
          kind: "llm",
          config: { llm },
          bindings: { amount: "request.amount" },
        },
        {
          id: "output",
          kind: "output",
          config: {},
          bindings: { text: "nodes.call.text" },
        },
      ],
      edges: [],
    },
    rules: {},
    operations: {},
    connections: {},
    model_bindings: {
      model_m_r1: {
        asset_id: "m",
        revision: 1,
        digest: "a".repeat(64),
        config: { model_ids: ["model"] },
      },
    },
  });
  const view = toEditorGraph(bundle.graph);
  const source = view.nodes.find((node) => node.id === "call");
  if (!source) throw new Error("缺少画布节点");
  const copied = normalizeEditorCopies(
    {
      ...view,
      nodes: [...view.nodes, { ...structuredClone(source), id: "random-copy" }],
    },
    bundle.graph,
  );
  const roundTrip = fromEditorGraph(copied, bundle.graph);
  const copy = roundTrip.nodes.find(
    (node) => node.id !== "call" && node.kind === "llm",
  );
  expect(copy?.config.llm).toEqual(llm);
  const changed = bindLlmAsset({
    bundle: { ...bundle, graph: roundTrip },
    node: roundTrip.nodes[0],
    kind: "model",
    binding: {
      asset_id: "m",
      revision: 2,
      digest: "b".repeat(64),
      config: { model_ids: ["new"] },
    },
  });
  expect(
    changed.graph.nodes.find((node) => node.id === copy?.id)?.config.llm
      ?.model_ref,
  ).toBe("model_m_r1");
  expect(changed.model_bindings?.model_m_r1.revision).toBe(1);
  const renamed = renamePolicyNode(changed.graph, "call", "renamed");
  expect(
    renamed.nodes.find((node) => node.id === "output")?.bindings.text,
  ).toBe("nodes.renamed.text");
  const deleted = fromEditorGraph(
    { ...copied, nodes: copied.nodes.filter((node) => node.id !== copy?.id) },
    roundTrip,
  );
  expect(deleted.nodes.some((node) => node.id === copy?.id)).toBe(false);
});
