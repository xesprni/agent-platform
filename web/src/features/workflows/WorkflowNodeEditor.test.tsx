/** 通过 Agent 选择与输入控件核对 MCP 节点，测试不执行任何工具。 */
import { useState } from "react";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { bundleSchema, type PolicyBundle } from "../../api/contracts";
import { workflowAgentSchema } from "../../api/workflowContracts";
import { chooseSelect } from "../../test-support/select";
import { WorkflowNodeEditor } from "./WorkflowNodeEditor";

function mount(disabled = false) {
  const initial = bundleSchema.parse({
    schema_version: 2,
    graph: {
      nodes: [
        {
          id: "mcp",
          kind: "agent",
          bindings: { order: "request.id" },
          config: {
            agent: workflowAgentSchema.parse({
              profile_id: "audit",
              revision: 2,
            }),
          },
        },
      ],
      edges: [],
    },
    operations: {},
    rules: {},
    connections: {},
  });
  let current = initial;
  function Harness() {
    const [bundle, setBundle] = useState<PolicyBundle>(initial);
    current = bundle;
    return (
      <WorkflowNodeEditor
        bundle={bundle}
        node={bundle.graph.nodes[0]}
        disabled={disabled}
        onChange={setBundle}
      />
    );
  }
  render(<Harness />);
  return () => current.graph.nodes[0].config.agent;
}
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
const agents = {
  items: [
    {
      id: "audit",
      name: "订单复核",
      enabled: true,
      revision: 5,
      active_revision: 4,
    },
    {
      id: "profile",
      name: "用户信息",
      enabled: true,
      revision: 3,
      active_revision: 3,
    },
  ],
  total: 2,
};

it("显示已固定版本，明确选择后才更新 Agent，输入变量和超时仍可编辑", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => Response.json(agents)),
  );
  const read = mount();
  expect(await screen.findByText("订单复核 · 固定 r2")).toBeVisible();
  expect(read()?.revision).toBe(2);
  await userEvent.click(
    screen.getByRole("button", { name: "改用已发布版本 r4" }),
  );
  expect(read()?.revision).toBe(4);
  await chooseSelect("Agent", "用户信息 · r3");
  expect(read()).toMatchObject({ profile_id: "profile", revision: 3 });
  const field = screen.getByRole("textbox", { name: "任务模板" });
  await userEvent.clear(field);
  await chooseSelect("插入输入字段", "{order}");
  expect(read()?.task_template).toBe("{order}");
  expect(screen.queryByRole("spinbutton")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: /超时设置/ }));
  expect(
    screen.getByRole("spinbutton", { name: "节点超时（秒）" }),
  ).toBeEnabled();
});

it("只读节点仍可查看模板和超时，不能切换 Agent 修订", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => Response.json(agents)),
  );
  mount(true);
  expect(await screen.findByText("订单复核 · 固定 r2")).toBeVisible();
  expect(screen.getByRole("combobox", { name: "Agent" })).toBeDisabled();
  expect(screen.getByRole("textbox", { name: "任务模板" })).toBeDisabled();
  expect(screen.queryByRole("combobox", { name: "插入输入字段" })).toBeNull();
  expect(screen.queryByRole("button", { name: /改用已发布版本/ })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: /超时设置/ }));
  expect(
    screen.getByRole("spinbutton", { name: "节点超时（秒）" }),
  ).toBeDisabled();
});

it("空目录说明如何获得可选 Agent，原版本保持不变", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => Response.json({ items: [], total: 0 })),
  );
  const read = mount();
  expect(await screen.findByText(/发布并启用 Agent/)).toBeVisible();
  expect(read()).toMatchObject({ profile_id: "audit", revision: 2 });
});
