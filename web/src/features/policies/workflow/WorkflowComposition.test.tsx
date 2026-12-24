import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { WorkflowComposition } from "./WorkflowComposition";
import { emptyBundle } from "../api";
import template from "../editors/ruleset-template.json";
import { WorkflowNodeLibrary } from "./WorkflowNodeLibrary";
const request = vi.hoisted(() => vi.fn());
vi.mock("../../../api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../api/client")>()),
  api: { request },
}));
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});
it("简单流程省略无关统计，添加规则和分支后按草稿实时显示", async () => {
  const bundle = emptyBundle();
  const onChange = vi.fn();
  const { rerender } = render(
    <WorkflowComposition
      bundle={bundle}
      disabled={false}
      onChange={onChange}
    />,
  );
  const summary = screen.getByRole("region", { name: "Workflow 组成" });
  expect(await within(summary).findByText("手动调试")).toBeVisible();
  expect(summary).toHaveTextContent("2 个节点");
  expect(summary).not.toHaveTextContent(/条规则|个分支/);
  expect(summary).toHaveTextContent("未配置");
  const updated = emptyBundle();
  updated.rules = { "review.json": template };
  updated.graph.nodes.push(
    {
      id: "review",
      kind: "ruleset",
      config: { rule_ref: "review.json" },
      bindings: {},
    },
    { id: "route", kind: "branch", config: {}, bindings: {} },
  );
  rerender(
    <WorkflowComposition
      bundle={updated}
      disabled={false}
      onChange={onChange}
    />,
  );
  expect(summary).toHaveTextContent("4 个节点");
  expect(summary).toHaveTextContent("2 条规则");
  expect(summary).toHaveTextContent("1 个分支节点");
  expect(onChange).not.toHaveBeenCalled();
});
it("入口按当前流程查询，只读显示真实绑定和停止状态", async () => {
  request.mockResolvedValue({
    total: 2,
    items: [
      { id: "trigger", kind: "http", name: "订单请求入口", enabled: true },
      { id: "stopped", kind: "kafka", name: "暂停的订单消息", enabled: false },
    ],
  });
  render(
    <MemoryRouter>
      <WorkflowComposition
        policyId="policy"
        bundle={emptyBundle()}
        disabled
        onChange={vi.fn()}
      />
    </MemoryRouter>,
  );
  await userEvent.click(
    await screen.findByRole("button", { name: /触发入口/ }),
  );
  const drawer = screen.getByRole("dialog", { name: "Workflow 触发入口" });
  expect(await within(drawer).findByText("订单请求入口")).toBeVisible();
  expect(within(drawer).getByText("已停止")).toBeVisible();
  expect(request).toHaveBeenCalledWith(
    "/policies/policy/entrypoints",
    expect.anything(),
    expect.objectContaining({ signal: expect.any(AbortSignal) }),
  );
  expect(within(drawer).getAllByText("尚未绑定此类入口")).toHaveLength(2);
});
it("未保存流程不请求入口，查看异步投递不修改草稿", async () => {
  const change = vi.fn();
  render(
    <MemoryRouter>
      <WorkflowComposition bundle={emptyBundle()} disabled onChange={change} />
    </MemoryRouter>,
  );
  await userEvent.click(screen.getByRole("button", { name: /结果投递/ }));
  expect(
    screen.getByRole("dialog", { name: "Workflow 结果投递" }),
  ).toHaveTextContent("补投不重新执行流程");
  expect(change).not.toHaveBeenCalled();
  expect(request).not.toHaveBeenCalled();
});
it("节点库按执行能力分组且可搜索MCP，明确Agent执行方式", async () => {
  const add = vi.fn();
  render(
    <WorkflowNodeLibrary open disabled={false} onClose={vi.fn()} onAdd={add} />,
  );
  await userEvent.type(
    screen.getByRole("textbox", { name: "搜索节点" }),
    "MCP",
  );
  const action = screen.getByRole("button", { name: /^MCP 协作/ });
  expect(action).toHaveTextContent("已发布 Agent");
  expect(screen.queryByRole("button", { name: /^数据库查询/ })).toBeNull();
  await userEvent.click(action);
  expect(add).toHaveBeenCalledWith("mcp");
});
