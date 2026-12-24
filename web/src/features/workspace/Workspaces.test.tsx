/** 工作台空状态不能绕过任务权限，同一取数失败只通知一次。 */
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { ToastProvider } from "../../components/ui";
import { Dashboard } from "./Workspaces";
let permissions: string[] = [];
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { username: "用户" },
    can: (item: string) => permissions.includes(item),
  }),
}));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it.each([["edit"], ["execute"], ["edit", "execute"]])(
  "按权限展示新建任务入口 %s",
  async (...grants) => {
    permissions = ["read", ...grants];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (path: string) =>
        path.includes("agent-threads")
          ? Response.json(
              { error: { code: "FORBIDDEN", message: "暂时无法查看对话" } },
              { status: 403 },
            )
          : Response.json({ items: [], total: 0 }),
      ),
    );
    render(
      <MemoryRouter>
        <ToastProvider>
          <Dashboard />
        </ToastProvider>
      </MemoryRouter>,
    );
    await screen.findByText("暂时没有任务");
    expect(screen.queryByText("创建任务") !== null).toBe(grants.length === 2);
    expect(await screen.findAllByRole("alert")).toHaveLength(1);
  },
);
