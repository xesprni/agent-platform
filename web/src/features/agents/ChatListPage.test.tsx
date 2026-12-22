/** 会话目录按真实聊天展示，创建与重试保持会话身份，页面不暴露配置管理。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { ChatListPage } from "./ChatListPage";
import { ChatConversationPage } from "./ChatConversationPage";
import { chooseSelect } from "../../test-support/select";

vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "u", tenant_id: "t" }, can: () => true }),
}));
vi.mock("./AgentChat", () => ({
  AgentChat: ({ initialThreadId }: { initialThreadId?: string }) => (
    <p>当前会话 {initialThreadId}</p>
  ),
}));
const agent = {
  id: "p",
  name: "分析助手",
  revision: 2,
  active_revision: 1,
  enabled: true,
  execution_available: true,
};
let bodies: Record<string, unknown>[];
let failFirst: boolean;
beforeEach(() => {
  bodies = [];
  failFirst = false;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      const path = String(input).replace("/admin/riskcenter", "");
      if (path === "/agent-threads" && options?.method === "POST") {
        bodies.push(JSON.parse(String(options.body)));
        if (failFirst && bodies.length === 1)
          return Response.json(
            { error: { code: "TEMPORARY", message: "暂时失败" } },
            { status: 503 },
          );
        return Response.json({
          id: "new-thread",
          profile_id: "p",
          title: "新聊天",
        });
      }
      if (path.startsWith("/agent-threads?"))
        return Response.json({
          items: [
            {
              id: "one",
              profile_id: "p",
              profile_name: agent.name,
              title: "订单分析",
              latest_run_status: "SUCCEEDED",
            },
            {
              id: "two",
              profile_id: "p",
              profile_name: agent.name,
              title: "提款分析",
            },
          ],
          total: 2,
        });
      if (path.startsWith("/agents?"))
        return Response.json({ items: [agent], total: 1 });
      if (path === "/agents/p") return Response.json(agent);
      throw new Error(`未声明请求 ${path}`);
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
function mount() {
  const router = createMemoryRouter(
    [
      { path: "/agents", element: <ChatListPage /> },
      { path: "/agents/:id", element: <ChatConversationPage /> },
    ],
    { initialEntries: ["/agents"] },
  );
  render(<RouterProvider router={router} />);
  return router;
}
it("同一个 Agent 的不同会话分别列出，并直达精确聊天且无管理入口", async () => {
  const router = mount();
  await screen.findByText("2 个会话");
  expect(screen.getAllByRole("row")).toHaveLength(3);
  expect(screen.queryByText("管理 Agent")).not.toBeInTheDocument();
  expect(screen.queryByText("发布与草稿")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("link", { name: "订单分析" }));
  expect(await screen.findByText("当前会话 one")).toBeInTheDocument();
  expect(new URLSearchParams(router.state.location.search).get("thread")).toBe(
    "one",
  );
  expect(screen.queryByText("编辑配置")).not.toBeInTheDocument();
  expect(
    screen.queryByRole("tab", { name: "版本与记录" }),
  ).not.toBeInTheDocument();
});
it("新建聊天写入真实会话，失败重试沿用幂等键并进入新会话", async () => {
  failFirst = true;
  const router = mount();
  fireEvent.click(await screen.findByRole("button", { name: "新建聊天" }));
  await chooseSelect("选择 Agent", "分析助手 · r1");
  fireEvent.click(screen.getByRole("button", { name: "开始聊天" }));
  await screen.findByText(/暂时失败/);
  fireEvent.click(screen.getByRole("button", { name: "重试进入聊天" }));
  expect(await screen.findByText("当前会话 new-thread")).toBeInTheDocument();
  expect(bodies).toHaveLength(2);
  expect(bodies[0]).toEqual(bodies[1]);
  expect(bodies[0].profile_id).toBe("p");
  expect(new URLSearchParams(router.state.location.search).get("thread")).toBe(
    "new-thread",
  );
});
