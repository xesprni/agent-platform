import { useState } from "react";
import { afterEach, expect, it } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { branchBundle } from "../branching.test-support";
import { BranchEditor } from "./BranchEditor";
import { MergeEditor } from "./MergeEditor";
import { chooseSelect } from "../../../test-support/select";
import type { PolicyBundle } from "../../../api/contracts";

afterEach(cleanup);
let current: PolicyBundle;
function Editor({
  kind = "branch",
  disabled = false,
}: {
  kind?: "branch" | "merge";
  disabled?: boolean;
}) {
  const [draft, setDraft] = useState(branchBundle);
  current = draft;
  const node = draft.graph.nodes.find((item) => item.kind === kind);
  if (!node) throw new Error("fixture 缺少节点");
  const Component = kind === "branch" ? BranchEditor : MergeEditor;
  return (
    <Component
      node={node}
      bundle={draft}
      disabled={disabled}
      onChange={setDraft}
    />
  );
}
it("新增条件、调整顺序、选择出口均写同一草稿，默认始终保留", async () => {
  render(<Editor />);
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "添加条件" }));
  await user.type(screen.getByLabelText("条件 2 · ZEN 表达式"), "true");
  await user.click(screen.getByRole("button", { name: "上移条件 条件 1" }));
  expect(
    current.graph.nodes.find((node) => node.kind === "branch")?.config.branch
      ?.cases[0].condition,
  ).toBe("true");
  await chooseSelect("条件 1 · 目标节点", "result_merge");
  expect(current.graph.edges).toContainEqual({
    source: "eligibility_branch",
    source_case: "case_1",
    target: "result_merge",
  });
  expect(screen.getByRole("region", { name: "默认分支" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "删除默认分支" })).toBeNull();
});
it("汇合来源建议按路径隔离，仍保留字段原文编辑", async () => {
  render(<Editor kind="merge" />);
  const region = screen.getByRole("region", { name: "汇合路径 分支条件命中" });
  await userEvent.click(
    within(region).getByRole("combobox", { name: "decision · 来源快捷选择" }),
  );
  expect(
    screen.getByRole("option", { name: "nodes.reject.decision" }),
  ).toBeVisible();
  expect(
    screen.queryByRole("option", { name: "nodes.signals.recommendation" }),
  ).toBeNull();
  await userEvent.keyboard("{Escape}");
  await userEvent.clear(within(region).getByLabelText("decision · 来源路径"));
  await userEvent.type(
    within(region).getByLabelText("decision · 来源路径"),
    "nodes.reject.decision",
  );
  expect(
    current.graph.nodes.find((node) => node.kind === "merge")?.config.merge
      ?.cases[0].bindings.decision,
  ).toBe("nodes.reject.decision");
});
it("只读时条件、排序、目标与映射不可编辑", () => {
  const view = render(<Editor disabled />);
  expect(screen.getByLabelText("条件 1 · ZEN 表达式")).toBeDisabled();
  expect(screen.getByRole("button", { name: "添加条件" })).toBeDisabled();
  view.unmount();
  render(<Editor kind="merge" disabled />);
  expect(screen.getByRole("combobox", { name: "对应条件分支" })).toBeDisabled();
  for (const field of screen.getAllByLabelText("decision · 来源路径"))
    expect(field).toBeDisabled();
});
