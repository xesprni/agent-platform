import { chooseSelect } from "../../test-support/select";
/** 候选切换与脏编辑保护验证；模型和网络分别在已有集成测试覆盖。 */
import { afterEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { PolicyDetail } from "./PolicyDetail";
import { emptyBundle, policyApi } from "./api";
import type { Change } from "../../api/contracts";

vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({ can: () => true }),
}));
vi.mock("./PolicyVersionHistory", () => ({ PolicyVersionHistory: () => null }));
vi.mock("./PolicyAssistant", () => ({
  PolicyAssistant: ({
    context,
    onSettled,
  }: {
    context: { change_id: string; expected_revision: number };
    onSettled: () => void;
  }) => (
    <div>
      <span>{`助手 ${context.change_id} r${context.expected_revision}`}</span>
      <button onClick={onSettled}>模拟 Agent 完成</button>
    </div>
  ),
}));
vi.mock("./ChangeEditor", () => ({
  ChangeEditor: ({
    change,
    onDirtyChange,
    refreshing,
  }: {
    change: Change;
    refreshing: boolean;
    onDirtyChange: (dirty: boolean) => void;
  }) => (
    <div>
      <span>{`画布 ${change.id} r${change.revision}`}</span>
      <button disabled={refreshing} onClick={() => onDirtyChange(true)}>
        修改本地画布
      </button>
      <button onClick={() => onDirtyChange(false)}>放弃测试编辑</button>
    </div>
  ),
}));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("Agent 完成不会覆盖脏画布，显式放弃后刷新，并按选中候选绑定助手", async () => {
  let revision = 1;
  const candidate = (id: string): Change => ({
    id,
    policy_id: "policy",
    revision,
    status: "DRAFT",
    bundle: emptyBundle(),
    base_version: null,
  });
  vi.spyOn(policyApi, "detail").mockResolvedValue({
    id: "policy",
    name: "测试策略",
    scenario: "test",
    active_version: null,
  });
  const changes = vi
    .spyOn(policyApi, "changes")
    .mockImplementation(async () => ({
      items: [candidate("draft-a"), candidate("draft-b")],
      total: 2,
    }));
  render(
    <RouterProvider
      router={createMemoryRouter(
        [{ path: "/policies/:id", element: <PolicyDetail /> }],
        { initialEntries: ["/policies/policy"] },
      )}
    />,
  );
  await screen.findByText("画布 draft-a r1");
  fireEvent.click(screen.getByRole("button", { name: "修改本地画布" }));
  revision = 2;
  fireEvent.click(screen.getByRole("tab", { name: "Agent 协作" }));
  fireEvent.click(screen.getByRole("button", { name: "模拟 Agent 完成" }));
  expect(changes).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("tab", { name: "流程编排" }));
  expect(screen.getByText("画布 draft-a r1")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("tab", { name: "Agent 协作" }));
  expect(
    screen.getByRole("button", { name: "读取 Agent 修改" }),
  ).toBeDisabled();
  fireEvent.click(screen.getByRole("tab", { name: "流程编排" }));
  fireEvent.click(screen.getByRole("button", { name: "放弃测试编辑" }));
  fireEvent.click(screen.getByRole("tab", { name: "Agent 协作" }));
  fireEvent.click(screen.getByRole("button", { name: "读取 Agent 修改" }));
  await screen.findByText("画布 draft-a r2");
  await chooseSelect("变更草稿", "draft-b · DRAFT · r2");
  expect(await screen.findByText("助手 draft-b r2")).toBeInTheDocument();
  revision = 3;
  fireEvent.click(screen.getByRole("button", { name: "模拟 Agent 完成" }));
  fireEvent.click(screen.getByRole("tab", { name: "流程编排" }));
  await waitFor(() =>
    expect(screen.getByText("画布 draft-b r3")).toBeInTheDocument(),
  );
});

it("Agent 重读响应迟到时，加载窗口禁止新编辑，返回后恢复可编辑", async () => {
  let release: () => void = () => {
    throw new Error("重读尚未开始");
  };
  const candidate: Change = {
    id: "draft-a",
    policy_id: "policy",
    revision: 1,
    status: "DRAFT",
    bundle: emptyBundle(),
    base_version: null,
  };
  vi.spyOn(policyApi, "detail").mockResolvedValue({
    id: "policy",
    name: "测试",
    scenario: "test",
    active_version: null,
  });
  vi.spyOn(policyApi, "changes")
    .mockResolvedValueOnce({ items: [candidate], total: 1 })
    .mockImplementationOnce(async () => {
      await new Promise<void>((resolve) => {
        release = resolve;
      });
      return { items: [{ ...candidate, revision: 2 }], total: 1 };
    });
  render(
    <RouterProvider
      router={createMemoryRouter(
        [{ path: "/policies/:id", element: <PolicyDetail /> }],
        { initialEntries: ["/policies/policy"] },
      )}
    />,
  );
  await screen.findByText("画布 draft-a r1");
  fireEvent.click(screen.getByRole("tab", { name: "Agent 协作" }));
  fireEvent.click(screen.getByRole("button", { name: "模拟 Agent 完成" }));
  fireEvent.click(screen.getByRole("tab", { name: "流程编排" }));
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "修改本地画布" })).toBeDisabled(),
  );
  fireEvent.click(screen.getByRole("button", { name: "修改本地画布" }));
  await act(async () => release());
  expect(await screen.findByText("画布 draft-a r2")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "修改本地画布" })).toBeEnabled();
});
