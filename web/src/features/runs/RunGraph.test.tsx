/** 历史图只依赖固定运行接口，缺失 trace 不推断成功，节点选择展示对应证据。 */
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import { RunGraph } from "./RunGraph";
import { layoutRunGraph } from "./graphLayout";
import type { PolicyBundle } from "../../api/contracts";

const graph: PolicyBundle["graph"] = {
  nodes: [
    {
      id: "output",
      kind: "output",
      config: {},
      bindings: { result: "nodes.fixed_rule" },
    },
    {
      id: "fixed_rule",
      kind: "ruleset",
      config: { rule_ref: "historical_table" },
      bindings: {},
    },
  ],
  edges: [],
};
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("按绑定依赖分层，不依赖节点声明顺序且合并重复控制边", () => {
  const layout = layoutRunGraph({
    ...graph,
    edges: [{ source: "fixed_rule", target: "output" }],
  });
  expect(layout.valid).toBe(true);
  expect(layout.edges).toHaveLength(1);
  expect(layout.nodes.find((node) => node.id === "fixed_rule")?.x).toBeLessThan(
    layout.nodes.find((node) => node.id === "output")?.x ?? 0,
  );
  expect(
    layoutRunGraph({
      ...graph,
      edges: [{ source: "output", target: "fixed_rule" }],
    }).valid,
  ).toBe(false);
  expect(
    layoutRunGraph({
      ...graph,
      edges: [{ source: "missing", target: "output" }],
    }).valid,
  ).toBe(false);
});

it("读取固定图并选择对应节点证据，不访问当前策略或草稿", async () => {
  const fetch = vi.fn<typeof globalThis.fetch>(async () =>
    Response.json({
      run_id: "historical-run",
      graph,
      bundle_digest: "fixed-digest",
      policy_version: 2,
      candidate_revision: null,
    }),
  );
  vi.stubGlobal("fetch", fetch);
  render(
    <RunGraph
      runId="historical-run"
      trace={{
        trace: [
          {
            node_id: "fixed_rule",
            status: "OK",
            elapsed_ms: 0,
            output: { decision: "REVIEW" },
          },
        ],
      }}
    />,
  );
  fireEvent.click(
    await screen.findByRole("button", {
      name: "查看节点 fixed_rule 的执行证据",
    }),
  );
  expect(screen.getByText("0 ms")).toBeInTheDocument();
  fireEvent.click(screen.getByText("输出与引擎证据"));
  fireEvent.click(await screen.findByRole("button", { name: "展开 output" }));
  expect(await screen.findByText(/REVIEW/)).toBeInTheDocument();
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch.mock.calls[0]?.[0]).toBe("/admin/platform/runs/historical-run/graph");
  fireEvent.click(
    screen.getByRole("button", { name: "查看节点 output 的执行证据" }),
  );
  expect(
    screen.getByText("此节点没有已记录的 trace，不能推断执行成功。"),
  ).toBeInTheDocument();
  expect(screen.queryByText("0 ms")).not.toBeInTheDocument();
});

it("没有固定图时显示明确空态而不读取当前策略", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({
        run_id: "legacy",
        graph: null,
        bundle_digest: "",
        policy_version: null,
        candidate_revision: null,
      }),
    ),
  );
  render(<RunGraph runId="legacy" trace={undefined} />);
  expect(
    await screen.findByText("此运行未保存业务策略图。"),
  ).toBeInTheDocument();
  expect(
    screen.queryByLabelText("策略依赖图，可横向滚动"),
  ).not.toBeInTheDocument();
});
