import { useState } from "react";
import { afterEach, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { branchBundle } from "../branching.test-support";
import { PolicyDraftInputs, usePolicyInput } from "../PolicyDraftInputs";
import { NodeIdentityEditor } from "./NodeIdentityEditor";
import type { PolicyBundle } from "../../../api/contracts";

afterEach(cleanup);
let current: PolicyBundle;
function Editor({ pendingInput = false }: { pendingInput?: boolean }) {
  const [bundle, setBundle] = useState(branchBundle);
  current = bundle;
  usePolicyInput(pendingInput);
  const node = bundle.graph.nodes.find((item) => item.kind === "branch");
  if (!node) throw new Error("fixture 缺少分支");
  return (
    <NodeIdentityEditor
      key={node.id}
      node={node}
      bundle={bundle}
      disabled={false}
      onChange={setBundle}
    />
  );
}

it("改名原子更新配对及出口，非法标识不写草稿", async () => {
  const user = userEvent.setup();
  render(
    <PolicyDraftInputs>
      <Editor />
    </PolicyDraftInputs>,
  );
  await user.clear(screen.getByLabelText("新节点 ID"));
  await user.type(screen.getByLabelText("新节点 ID"), "123");
  await user.click(screen.getByRole("button", { name: "应用节点 ID" }));
  expect(screen.getByText(/节点 ID 须以字母开头/)).toBeVisible();
  expect(current.graph.nodes.some((node) => node.id === "123")).toBe(false);
  await user.clear(screen.getByLabelText("新节点 ID"));
  await user.type(screen.getByLabelText("新节点 ID"), "gate");
  await user.click(screen.getByRole("button", { name: "应用节点 ID" }));
  expect(
    current.graph.nodes.find((node) => node.kind === "merge")?.config.merge
      ?.branch_ref,
  ).toBe("gate");
  expect(
    current.graph.edges.find((edge) => edge.source_case === "blocked")?.source,
  ).toBe("gate");
});

it("存在其他未应用输入时先保护，取消保留标识缓冲和原草稿", async () => {
  const user = userEvent.setup();
  render(
    <PolicyDraftInputs>
      <Editor pendingInput />
    </PolicyDraftInputs>,
  );
  await user.clear(screen.getByLabelText("新节点 ID"));
  await user.type(screen.getByLabelText("新节点 ID"), "gate");
  await user.click(screen.getByRole("button", { name: "应用节点 ID" }));
  expect(screen.getByRole("alertdialog")).toHaveTextContent("放弃未应用的输入？");
  await user.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(screen.getByLabelText("新节点 ID")).toHaveValue("gate");
  expect(current.graph.nodes.some((node) => node.id === "gate")).toBe(false);
  await user.click(screen.getByRole("button", { name: "应用节点 ID" }));
  await user.click(screen.getByRole("button", { name: "放弃输入并切换" }));
  expect(current.graph.nodes.some((node) => node.id === "gate")).toBe(true);
});
