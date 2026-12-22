/** 历史ZEN规则的展示兼容不能生成草稿修改，也不能隐藏真正的结构错误。 */
import type { DecisionGraphType } from "@gorules/jdm-editor";
import { useEffect, type ReactNode } from "react";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { emptyBundle } from "./api";
import RuleSetEditor from "./RuleSetEditor";
import template from "./editors/ruleset-template.json";

vi.mock("./jdmSetup", () => ({}));
vi.mock("@gorules/zen-engine-wasm", () => ({
  validateExpression: () => null,
  validateUnaryExpression: () => null,
}));
vi.mock("@gorules/jdm-editor", () => ({
  JdmConfigProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
  DecisionGraph: ({
    value,
    onChange,
  }: {
    value: DecisionGraphType;
    onChange: (value: DecisionGraphType) => void;
  }) => {
    // 锁定SDK在setDecisionGraph后以100ms防抖回传挂载/受控更新值；不是静默展示组件。
    useEffect(() => {
      const timer = setTimeout(() => {
        onChange({ edges: value.edges, nodes: value.nodes });
      }, 100);
      return () => clearTimeout(timer);
    }, [value, onChange]);
    return (
      <div aria-label="规则画布">
        {value.edges.length} 条连线
        <button
          onClick={() =>
            onChange({
              ...value,
              nodes: value.nodes.map((node, index) =>
                index === 0 ? { ...node, name: "用户修改名称" } : node,
              ),
            })
          }
        >
          修改规则名称
        </button>
      </div>
    );
  },
}));
beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it("省略展示边类型的旧规则可打开，零自动修改", () => {
  const bundle = emptyBundle();
  bundle.rules.example = {
    nodes: [
      { id: "in", name: "输入", type: "inputNode" },
      { id: "out", name: "输出", type: "outputNode" },
    ],
    edges: [{ id: "e1", sourceId: "in", targetId: "out" }],
  };
  const original = structuredClone(bundle);
  const changed = vi.fn();
  const view = render(
    <RuleSetEditor
      rule={bundle.rules.example}
      onChange={changed}
      disabled={false}
    />,
  );
  expect(screen.getByLabelText("规则画布")).toHaveTextContent("1 条连线");
  act(() => vi.advanceTimersByTime(100));
  expect(changed).not.toHaveBeenCalled();
  expect(bundle).toEqual(original);
  // 外部候选刷新造成的受控值回声同样不能写回或让编辑页变脏。
  view.rerender(
    <RuleSetEditor
      rule={structuredClone(bundle.rules.example)}
      onChange={changed}
      disabled={false}
    />,
  );
  act(() => vi.advanceTimersByTime(100));
  expect(changed).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "修改规则名称" }));
  expect(changed).toHaveBeenCalledTimes(1);
  expect(changed.mock.calls[0][0].nodes[0].name).toBe("用户修改名称");
  expect(bundle).toEqual(original);
});

it("显式非法边类型显示具体路径并保留原规则", () => {
  const bundle = emptyBundle();
  bundle.rules.example = {
    nodes: [],
    edges: [{ id: "e1", sourceId: "in", targetId: "out", type: "bad" }],
  };
  const changed = vi.fn();
  render(
    <RuleSetEditor
      rule={bundle.rules.example}
      onChange={changed}
      disabled={false}
    />,
  );
  expect(screen.getByText(/edges\[0\]\.type/)).toBeInTheDocument();
  expect(screen.queryByLabelText("规则画布")).not.toBeInTheDocument();
  expect(changed).not.toHaveBeenCalled();
});

it("新建规则使用完整条件表达式，并排在默认规则前", () => {
  const changed = vi.fn();
  render(<RuleSetEditor rule={template} onChange={changed} disabled={false} />);
  const first = within(screen.getByRole("region", { name: "规则 1" }));
  expect(first.getByLabelText("条件表达式")).toHaveValue("amount >= 1000");
  expect(first.getByLabelText("输出表达式 · decision")).toHaveValue('"REVIEW"');
  expect(changed).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: "新建规则" }));
  const table = changed.mock.calls[0][0].nodes[1].content;
  const added = table.inputs[1];
  expect(added.field).toBeUndefined();
  expect(table.rules).toEqual([
    { ...template.nodes[1].content?.rules[0], [added.id]: "" },
    { _id: expect.any(String), amount: "", [added.id]: "false" },
    { ...template.nodes[1].content?.rules[1], [added.id]: "" },
  ]);
});

it("修改旧比较时只替换这条规则的条件，保留输出和其余规则", () => {
  const changed = vi.fn();
  render(<RuleSetEditor rule={template} onChange={changed} disabled={false} />);
  const first = within(screen.getByRole("region", { name: "规则 1" }));
  const condition = "amount >= 500 and amount < 1000";
  fireEvent.change(first.getByLabelText("条件表达式"), {
    target: { value: condition },
  });
  const table = changed.mock.calls[0][0].nodes[1].content;
  expect(table.rules).toEqual([
    {
      _id: "large",
      amount: "",
      [table.inputs[1].id]: condition,
      decision: '"REVIEW"',
    },
    { ...template.nodes[1].content?.rules[1], [table.inputs[1].id]: "" },
  ]);
});
