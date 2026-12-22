import { useState } from "react";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import type { PolicyBundle, PolicyNode } from "../../../api/contracts";
import { chooseSelect } from "../../../test-support/select";
import { emptyBundle } from "../api";
import { PolicyDraftInputs, usePolicyDraftInputs } from "../PolicyDraftInputs";
import { NodeInputFields } from "./NodeInputFields";

afterEach(cleanup);

function Editor({
  bundle,
  disabled = false,
  changed,
}: {
  bundle: PolicyBundle;
  disabled?: boolean;
  changed: (bindings: PolicyNode["bindings"]) => void;
}) {
  const [node, setNode] = useState(bundle.graph.nodes[0]);
  const { blocking } = usePolicyDraftInputs();
  return (
    <>
      <NodeInputFields
        bundle={{
          ...bundle,
          graph: {
            ...bundle.graph,
            nodes: [node, ...bundle.graph.nodes.slice(1)],
          },
        }}
        node={node}
        disabled={disabled}
        onChange={(bindings) => {
          setNode({ ...node, bindings });
          changed(bindings);
        }}
      />
      {blocking && <span>尚未应用</span>}
    </>
  );
}

const byAction = (name: string) => screen.getByRole("button", { name });

it("空白请求不虚构来源。输入名称后一键绑定同名请求，重复添加不会覆盖", async () => {
  const changed = vi.fn();
  const user = userEvent.setup();
  render(
    <PolicyDraftInputs>
      <Editor bundle={emptyBundle()} changed={changed} />
    </PolicyDraftInputs>,
  );
  expect(screen.queryByRole("combobox")).toBeNull();
  const name = screen.getByRole("textbox", { name: "输入绑定新字段" });
  await user.type(name, "amount");
  expect(screen.getByText("尚未应用")).toBeVisible();
  await user.click(byAction("绑定同名请求"));
  expect(changed).toHaveBeenCalledWith({ amount: "request.amount" });
  expect(screen.queryByText("尚未应用")).toBeNull();
  await user.type(name, "amount");
  await user.click(byAction("绑定同名请求"));
  expect(changed).toHaveBeenCalledTimes(1);
  expect(screen.getByText(/字段已存在/)).toBeVisible();
  expect(name).toHaveValue("amount");
});

it("点选请求和上游同名字段会自动区分，仍可重命名、手填和移除", async () => {
  const bundle = emptyBundle();
  bundle.input_schema = { properties: { amount: { type: "number" } } };
  bundle.graph.nodes.unshift({
    id: "target",
    kind: "agent",
    config: {},
    bindings: {},
  });
  bundle.graph.nodes[1].bindings = { amount: "request.amount" };
  bundle.graph.edges.push({ source: "request", target: "target" });
  const changed = vi.fn();
  const user = userEvent.setup();
  render(<Editor bundle={bundle} changed={changed} />);
  await user.click(byAction("添加 流程请求 的 amount"));
  await user.click(byAction("添加 request 的 amount"));
  expect(changed).toHaveBeenLastCalledWith({
    amount: "request.amount",
    request_amount: "nodes.request.amount",
  });
  expect(byAction("添加 request 的 amount")).toBeDisabled();
  const alias = screen.getByRole("textbox", {
    name: "request_amount · 目标字段",
  });
  await user.clear(alias);
  await user.type(alias, "total{Enter}");
  const path = screen.getByRole("textbox", { name: "total · 来源路径" });
  await user.clear(path);
  await user.type(path, "request.order.total");
  await user.click(byAction("删除输入绑定 amount"));
  expect(changed).toHaveBeenLastCalledWith({ total: "request.order.total" });
});

it("候选中不出现自身、连线下游、隐式绑定下游或输出节点", () => {
  const bundle = emptyBundle();
  bundle.graph.nodes = [
    {
      id: "step",
      kind: "aggregate",
      config: { expressions: { rate: "1" } },
      bindings: {},
    },
    { id: "next", kind: "context", config: {}, bindings: { x: "request.x" } },
    { id: "last", kind: "data", config: {}, bindings: { x: "nodes.next.x" } },
    {
      id: "inherited",
      kind: "ruleset",
      config: { inherit_input_from: "last" },
      bindings: {},
    },
    bundle.graph.nodes[1],
  ];
  bundle.graph.edges = [{ source: "step", target: "next" }];
  render(<Editor bundle={bundle} changed={vi.fn()} />);
  expect(screen.queryByRole("group", { name: "从已有字段添加" })).toBeNull();
  expect(screen.queryByRole("combobox")).toBeNull();
});

it("字段多时可搜索选择，组装完整嵌套请求路径并保留手动输入", async () => {
  const bundle = emptyBundle();
  bundle.input_schema = {
    properties: {
      order: { properties: { amount: {}, fee: {}, user: {}, bonus: {} } },
    },
  };
  const changed = vi.fn();
  render(<Editor bundle={bundle} changed={changed} />);
  const user = userEvent.setup();
  const name = screen.getByRole("textbox", { name: "输入绑定新字段" });
  await user.type(name, "custom");
  await chooseSelect("从已有字段添加", "order.amount");
  expect(changed).toHaveBeenLastCalledWith({ amount: "request.order.amount" });
  expect(name).toHaveValue("custom");
});

it("知识库直接绑定 query，调整问题来源也只保留一个字段", async () => {
  const bundle = emptyBundle();
  bundle.graph.nodes[0].kind = "knowledge";
  bundle.input_schema = { properties: { question: {}, content: {} } };
  const changed = vi.fn();
  render(<Editor bundle={bundle} changed={changed} />);
  const user = userEvent.setup();
  await user.click(byAction("选择 流程请求 的 question"));
  expect(changed).toHaveBeenLastCalledWith({ query: "request.question" });
  await user.click(byAction("选择 流程请求 的 content"));
  expect(changed).toHaveBeenLastCalledWith({ query: "request.content" });
  expect(screen.getByLabelText("客户问题来源")).toHaveValue("request.content");
  expect(screen.queryByRole("button", { name: "添加字段" })).toBeNull();
});

it("只读时禁止快捷绑定和手动修改", () => {
  const bundle = emptyBundle();
  bundle.input_schema = { properties: { amount: {} } };
  const changed = vi.fn();
  render(<Editor bundle={bundle} changed={changed} disabled />);
  expect(byAction("添加 流程请求 的 amount")).toBeDisabled();
  expect(byAction("绑定同名请求")).toBeDisabled();
  expect(
    screen.getByRole("textbox", { name: "输入绑定新字段" }),
  ).toBeDisabled();
  expect(changed).not.toHaveBeenCalled();
});
