import { chooseSelect, readSelectedValue } from "../../test-support/select";
/** 编辑器替身隔离 WASM 渲染，验证业务图回写、只读保护及属性栏交互。 */
import type { DecisionGraphType } from "@gorules/jdm-editor";
import { useState, type ReactNode } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { bundleSchema, type PolicyBundle } from "../../api/contracts";
import PolicyCanvas from "./PolicyCanvas";
import { emptyBundle } from "./api";
import { toEditorGraph } from "./graphAdapter";
const { selectGraphNode } = vi.hoisted(() => ({ selectGraphNode: vi.fn() }));
vi.mock("./jdmSetup", () => ({}));
vi.mock("@gorules/jdm-editor", async () => {
  const { forwardRef, useImperativeHandle } = await import("react");
  return {
    JdmConfigProvider: ({ children }: { children: ReactNode }) => (
      <>{children}</>
    ),
    DecisionGraph: forwardRef(
      (
        {
          value,
          onChange,
        }: {
          value: DecisionGraphType;
          onChange: (graph: DecisionGraphType) => void;
        },
        ref,
      ) => {
        useImperativeHandle(ref, () => ({
          triggerNodeSelect: selectGraphNode,
        }));
        return (
          <div aria-label="测试画布">
            <span aria-label="画布连线数量">{value.edges.length}</span>
            {/* 故意允许只读替身发回调，验证宿主仍拒绝业务修改。 */}
            <button onClick={() => onChange({ ...value, edges: [] })}>
              模拟画布删除连线
            </button>
          </div>
        );
      },
    ),
    GraphNode: () => null,
  };
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

it("可编辑画布先显示骨架再加载 JDM 画布", async () => {
  render(
    <PolicyCanvas bundle={emptyBundle()} disabled={false} onChange={vi.fn()} />,
  );
  expect(
    screen.getByRole("status", { name: "策略画布加载中" }),
  ).toBeInTheDocument();
  expect(await screen.findByLabelText("测试画布")).toBeInTheDocument();
});
it("画布兜底入口使用策略级配置且只读仍可查看", async () => {
  const changed = vi.fn();
  render(
    <PolicyCanvas
      bundle={{
        ...emptyBundle(),
        fallback: { result: { decision: "REVIEW" } },
      }}
      disabled
      onChange={changed}
    />,
  );
  await userEvent.click(screen.getByRole("button", { name: "流程设置" }));
  expect(
    screen.getByRole("menuitem", { name: "高级依赖包配置" }),
  ).toBeDisabled();
  await userEvent.click(
    screen.getByRole("menuitem", { name: "执行兜底 · 已配置" }),
  );
  const drawer = screen.getByRole("dialog", { name: "执行兜底" });
  expect(
    await within(drawer).findByRole("switch", { name: "配置执行兜底" }),
  ).toBeDisabled();
  const preview = await within(drawer).findByRole("region", {
    name: "策略内部兜底结果",
  });
  expect(
    JSON.parse(preview.querySelector("pre code")?.textContent ?? ""),
  ).toEqual({ decision: "REVIEW" });
  expect(changed).not.toHaveBeenCalled();
});
const bundle = bundleSchema.parse({
  schema_version: 2,
  graph: {
    nodes: [{ id: "input", kind: "context", config: {}, bindings: {} }],
    edges: [],
  },
  rules: {},
  operations: {},
  connections: {},
});
it("流程设置可独立打开消息映射和高级依赖，关闭后保留画布和草稿", async () => {
  const user = userEvent.setup();
  const changed = vi.fn();
  render(
    <PolicyCanvas bundle={emptyBundle()} disabled={false} onChange={changed} />,
  );
  const canvas = await screen.findByLabelText("测试画布");
  const settings = screen.getByRole("button", { name: "流程设置" });
  for (const name of ["Kafka 消息输入", "高级依赖包配置"]) {
    await user.click(settings);
    await user.click(screen.getByRole("menuitem", { name }));
    expect(await screen.findByRole("dialog", { name })).toBeVisible();
    expect(screen.queryByRole("menu")).toBeNull();
    await user.keyboard("{Escape}");
    expect(settings).toHaveFocus();
  }
  expect(await screen.findByLabelText("测试画布")).toBe(canvas);
  expect(screen.getByRole("button", { name: "节点配置" })).toHaveAttribute(
    "aria-expanded",
    "false",
  );
  expect(changed).not.toHaveBeenCalled();
});

it.each([
  ["Skill 节点", "llm", "Skill"],
  ["MCP 节点", "agent", "MCP"],
] as const)(
  "快捷入口 %s 沿用原执行类型和任务模板",
  async (name, kind, capability) => {
    const changed = vi.fn();
    render(
      <PolicyCanvas
        bundle={emptyBundle()}
        disabled={false}
        onChange={changed}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name }));
    expect(changed).toHaveBeenCalledTimes(1);
    const next: PolicyBundle = changed.mock.calls[0][0];
    expect(next.graph.nodes).toHaveLength(3);
    expect(next.graph.nodes.at(-1)).toMatchObject({
      kind,
      config: {
        [kind]: { task_template: expect.stringContaining(capability) },
      },
    });
  },
);

it("默认让画布占据空间；展开及收起不修改业务配置", async () => {
  const user = userEvent.setup();
  const changed = vi.fn();
  render(<PolicyCanvas bundle={bundle} disabled={false} onChange={changed} />);
  expect(screen.getByRole("button", { name: "节点配置" })).toHaveAttribute(
    "aria-expanded",
    "false",
  );
  expect(
    screen.queryByRole("combobox", { name: "当前节点" }),
  ).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "节点配置" }));
  expect(
    await screen.findByRole("combobox", { name: "当前节点" }),
  ).toBeEnabled();
  expect(readSelectedValue("当前节点")).toBe("input");
  await user.click(screen.getByRole("button", { name: "收起节点配置" }));
  expect(changed).not.toHaveBeenCalled();
});
it("新增节点自动打开属性并保留原有图节点", async () => {
  const user = userEvent.setup();
  const changed = vi.fn();
  render(<PolicyCanvas bundle={bundle} disabled={false} onChange={changed} />);
  await user.click(screen.getByRole("button", { name: "添加节点" }));
  await user.click(await screen.findByRole("button", { name: /^数据操作/ }));
  expect(screen.getByRole("button", { name: "收起节点配置" })).toHaveAttribute(
    "aria-expanded",
    "true",
  );
  expect(changed).toHaveBeenCalledTimes(1);
  expect(changed.mock.calls[0][0].graph.nodes).toEqual([
    bundle.graph.nodes[0],
    expect.objectContaining({
      id: "data_1",
      kind: "data",
      config: {},
      bindings: {},
    }),
  ]);
});
it("只读版本仍能查看属性，但不能添加节点", async () => {
  const changed = vi.fn();
  render(<PolicyCanvas bundle={bundle} disabled onChange={changed} />);
  expect(screen.getByRole("button", { name: "添加节点" })).toBeDisabled();
  expect(screen.getByLabelText("策略画布（只读）")).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "节点配置" }));
  expect(
    await screen.findByRole("combobox", { name: "当前节点" }),
  ).toBeEnabled();
  expect(changed).not.toHaveBeenCalled();
});

it("默认连线删除回写唯一草稿，保存正文重载后不复活", async () => {
  const { useState } = await import("react");
  let stored: PolicyBundle = emptyBundle();
  function DraftCanvas() {
    const [draft, setDraft] = useState(stored);
    return (
      <PolicyCanvas
        bundle={draft}
        disabled={false}
        onChange={(next) => {
          stored = bundleSchema.parse(JSON.parse(JSON.stringify(next)));
          setDraft(next);
        }}
      />
    );
  }
  const view = render(<DraftCanvas />);
  expect(screen.getByLabelText("画布连线数量")).toHaveTextContent("1");
  await userEvent.click(
    screen.getByRole("button", { name: "模拟画布删除连线" }),
  );
  expect(screen.getByLabelText("画布连线数量")).toHaveTextContent("0");
  expect(stored.graph.edges).toEqual([]);
  expect(
    stored.graph.nodes.find((node) => node.id === "output")?.bindings,
  ).toEqual({});
  view.unmount();
  render(<PolicyCanvas bundle={stored} disabled={false} onChange={vi.fn()} />);
  expect(screen.getByLabelText("画布连线数量")).toHaveTextContent("0");
  expect(toEditorGraph(stored.graph).edges).toEqual([]);
});

it("只读候选不加载编辑器且保留业务图", async () => {
  const changed = vi.fn();
  const original = emptyBundle();
  render(<PolicyCanvas bundle={original} disabled onChange={changed} />);
  expect(screen.getByLabelText("策略画布（只读）")).toBeVisible();
  expect(screen.queryByRole("button", { name: "模拟画布删除连线" })).toBeNull();
  expect(screen.getAllByText("output").length).toBeGreaterThan(0);
  expect(changed).not.toHaveBeenCalled();
  expect(original.graph.nodes[1].bindings).toEqual({ result: "nodes.request" });
});

it("只读画布可打开依赖抽屉，键盘关闭回焦且重开不重建画布", async () => {
  const user = userEvent.setup();
  const changed = vi.fn();
  render(<PolicyCanvas bundle={emptyBundle()} disabled onChange={changed} />);
  const canvas = screen.getByLabelText("策略画布（只读）");
  const trigger = screen.getByRole("button", { name: "数据依赖 · 1 组" });
  await user.click(trigger);
  const drawer = screen.getByRole("dialog", { name: "数据依赖 · 1 组" });
  expect(within(drawer).getByText("绑定字段：result")).toBeInTheDocument();
  expect(
    within(drawer).getByRole("button", {
      name: "定位 output 节点（来源 request）",
    }),
  ).toBeEnabled();
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(trigger).toHaveFocus();
  await user.click(trigger);
  await user.click(screen.getByRole("button", { name: "关闭侧栏" }));
  expect(screen.getByLabelText("策略画布（只读）")).toBe(canvas);
  expect(changed).not.toHaveBeenCalled();
});

it("空依赖保留可达入口和说明", async () => {
  render(<PolicyCanvas bundle={bundle} disabled={false} onChange={vi.fn()} />);
  await userEvent.click(
    screen.getByRole("button", { name: "数据依赖 · 0 组" }),
  );
  expect(screen.getByRole("dialog", { name: "数据依赖 · 0 组" })).toBeVisible();
  expect(screen.getByRole("status")).toHaveTextContent("暂无节点间数据依赖");
  expect(screen.queryByRole("list", { name: "节点数据依赖" })).toBeNull();
});

it("打开的依赖抽屉随最新草稿更新，不保留已删除的字段绑定", async () => {
  const original = emptyBundle();
  const changed = vi.fn();
  const view = render(
    <PolicyCanvas bundle={original} disabled onChange={changed} />,
  );
  await userEvent.click(
    screen.getByRole("button", { name: "数据依赖 · 1 组" }),
  );
  const updated = {
    ...original,
    graph: {
      ...original.graph,
      nodes: original.graph.nodes.map((node) =>
        node.id === "output"
          ? { ...node, bindings: { amount: "nodes.request.amount" } }
          : node,
      ),
    },
  };
  view.rerender(<PolicyCanvas bundle={updated} disabled onChange={changed} />);
  expect(screen.getByText("绑定字段：amount")).toBeInTheDocument();
  expect(screen.queryByText("绑定字段：result")).toBeNull();
  view.rerender(<PolicyCanvas bundle={bundle} disabled onChange={changed} />);
  expect(screen.getByRole("dialog", { name: "数据依赖 · 0 组" })).toBeVisible();
  expect(screen.getByRole("status")).toHaveTextContent("暂无节点间数据依赖");
  expect(changed).not.toHaveBeenCalled();
});

it("抽屉定位在确认后才改变画布选择，取消保留节点原文和抽屉", async () => {
  const { PolicyDraftInputs } = await import("./PolicyDraftInputs");
  const { useState } = await import("react");
  function Editor() {
    const [draft, setDraft] = useState(emptyBundle());
    return (
      <PolicyDraftInputs>
        <PolicyCanvas bundle={draft} disabled={false} onChange={setDraft} />
      </PolicyDraftInputs>
    );
  }
  render(<Editor />);
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "节点配置" }));
  await user.click(await screen.findByRole("tab", { name: "执行配置" }));
  await user.click(screen.getByText("高级节点配置与绑定"));
  const raw = screen.getByLabelText("节点 config JSON");
  await user.clear(raw);
  await user.type(raw, "unapplied");
  await user.click(screen.getByRole("button", { name: "数据依赖 · 1 组" }));
  await user.click(
    screen.getByRole("button", { name: "定位 output 节点（来源 request）" }),
  );
  expect(selectGraphNode).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(screen.getByRole("dialog", { name: "数据依赖 · 1 组" })).toBeVisible();
  expect(raw).toHaveValue("unapplied");
  expect(selectGraphNode).not.toHaveBeenCalled();
  await user.click(
    screen.getByRole("button", { name: "定位 output 节点（来源 request）" }),
  );
  await user.click(screen.getByRole("button", { name: "放弃输入并切换" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(readSelectedValue("当前节点")).toBe("output");
  expect(selectGraphNode).toHaveBeenCalledExactlyOnceWith("output", "only");
});

it("节点未应用 JSON 在切节点前保护，取消保留，结构化编辑不会重挂载丢失原文", async () => {
  const { PolicyDraftInputs } = await import("./PolicyDraftInputs");
  const { useState } = await import("react");
  const nextBundle = {
    ...bundle,
    graph: {
      ...bundle.graph,
      nodes: [
        ...bundle.graph.nodes,
        { id: "output", kind: "output" as const, config: {}, bindings: {} },
      ],
    },
  };
  function Editor() {
    const [draft, setDraft] = useState(nextBundle);
    return (
      <PolicyDraftInputs>
        <PolicyCanvas bundle={draft} disabled={false} onChange={setDraft} />
      </PolicyDraftInputs>
    );
  }
  render(<Editor />);
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "节点配置" }));
  await user.click(await screen.findByRole("tab", { name: "执行配置" }));
  await user.click(screen.getByText("高级节点配置与绑定"));
  const raw = screen.getByLabelText("节点 config JSON");
  await user.clear(raw);
  await user.type(raw, "unapplied");
  await user.click(screen.getByRole("button", { name: "执行条件" }));
  await user.type(
    screen.getByLabelText("执行条件（ZEN 表达式，可空）"),
    "amount > 0",
  );
  expect(screen.getByLabelText("节点 config JSON")).toHaveValue("unapplied");
  await chooseSelect("当前节点", "output · 输出");
  await user.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(readSelectedValue("当前节点")).toBe("input");
  expect(raw).toHaveValue("unapplied");
  await chooseSelect("当前节点", "output · 输出");
  await user.click(screen.getByRole("button", { name: "放弃输入并切换" }));
  expect(readSelectedValue("当前节点")).toBe("output");
});

it("新增分支按步骤填写，回退能继续编辑，返回画布保留输入", async () => {
  function Draft() {
    const [draft, setDraft] = useState(emptyBundle);
    return <PolicyCanvas bundle={draft} disabled={false} onChange={setDraft} />;
  }
  const user = userEvent.setup();
  render(<Draft />);
  const click = (name: string) =>
    user.click(screen.getByRole("button", { name }));
  await click("条件分支");
  expect(await screen.findByRole("tab", { name: "基本信息" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(screen.getByLabelText("节点 ID")).toHaveAttribute("readonly");
  await user.type(screen.getByLabelText("节点名称"), "金额判断");
  await click("下一步 · 选择输入");
  await user.type(screen.getByLabelText("输入绑定新字段"), "amount");
  await click("绑定同名请求");
  await click("下一步 · 执行配置");
  expect(screen.getByText("输入字段 · amount")).toBeVisible();
  await click("上一步");
  expect(screen.getByLabelText("amount · 来源路径")).toHaveValue(
    "request.amount",
  );
  await click("上一步");
  expect(screen.getByLabelText("节点名称")).toHaveValue("金额判断");
  await user.click(await screen.findByRole("tab", { name: "执行配置" }));
  await click("返回画布");
  expect(screen.getByRole("button", { name: "节点配置" })).toHaveAttribute(
    "aria-expanded",
    "false",
  );
});

it("常用单项能力直接出现在工具栏，条件分支仍初始化默认出口", async () => {
  const changed = vi.fn();
  render(<PolicyCanvas bundle={bundle} disabled={false} onChange={changed} />);
  for (const name of [
    "规则集节点",
    "Skill 节点",
    "API 节点",
    "Database 节点",
    "MCP 节点",
    "知识库节点",
  ])
    expect(
      within(screen.getByRole("group", { name: "添加业务节点" })).getByRole(
        "button",
        { name },
      ),
    ).toBeEnabled();
  expect(screen.getByRole("button", { name: "分支汇合" })).toBeEnabled();
  await userEvent.click(screen.getByRole("button", { name: "条件分支" }));
  const next = changed.mock.calls[0][0];
  expect(next.graph.control_flow_version).toBe(1);
  expect(next.graph.nodes.at(-1).config.branch.default_case).toEqual({
    id: "default",
    label: "默认",
  });
});

it("节点配置按职能和输入/执行/输出分区，新节点库不提供子 Workflow", async () => {
  const user = userEvent.setup();
  render(<PolicyCanvas bundle={bundle} disabled={false} onChange={vi.fn()} />);
  await user.click(screen.getByRole("button", { name: "节点配置" }));
  for (const name of ["基本信息", "选择输入", "执行配置"]) {
    await user.click(await screen.findByRole("tab", { name }));
    expect(screen.getByRole("tabpanel", { name })).toBeVisible();
  }
  await user.click(screen.getByRole("button", { name: "添加节点" }));
  expect(
    screen.queryByRole("button", { name: /组合节点|子 Workflow/ }),
  ).not.toBeInTheDocument();
});
