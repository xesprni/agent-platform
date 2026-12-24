/** 数据路由迁移的集成回归：真实身份Provider、应用壳层及Agent草稿，不替换路由器。 */
import { StrictMode } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { applicationRoutes } from "./App";
import { resetSession } from "../features/auth/session";
import { api } from "../api/client";
import { ThemeDefaults } from "../theme/preferences";
import { AgentEditPage } from "../features/agents/AgentEditPage";
import type { RouteObject } from "react-router-dom";
import { defaultConfig } from "../features/agents/types";

// 此组验证路由装配，不依赖这些页面内部业务；Agent详情与登录页面保持真实实现。
vi.mock("../features/policies/PolicyList", () => ({
  PolicyList: () => <h1>策略列表内容</h1>,
}));
vi.mock("../features/runs/RunsPage", () => ({
  RunsPage: () => <h1>运行列表内容</h1>,
}));
vi.mock("../features/resources/ResourcesPage", () => ({
  ResourcesPage: ({ kind }: { kind: string }) => <h1>资源 {kind}</h1>,
}));

const identity = {
  mfa_enabled: true,
  id: "operator-a",
  tenant_id: "test-tenant",
  username: "operator",
  permissions: ["read", "edit", "publish", "security.read"],
};
const requests: { path: string; method: string }[] = [];
let profile = {
  id: "agent-a",
  name: "原配置名称",
  revision: 2,
  active_revision: null,
  enabled: false,
  visibility: "private",
  owner_id: identity.id,
  execution_available: true,
  config: defaultConfig(),
};
let refreshAvailable = false;
beforeEach(() => {
  refreshAvailable = false;
  resetSession();
  Object.defineProperty(navigator, "locks", {
    configurable: true,
    value: {
      request: async (
        _name: string,
        _options: unknown,
        callback: () => Promise<unknown>,
      ) => callback(),
    },
  });
  requests.length = 0;
  sessionStorage.clear();
  profile = { ...profile, name: "原配置名称", revision: 2 };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      const path = String(input).replace("/admin/platform", "");
      const method = options?.method ?? "GET";
      requests.push({ path, method });
      if (path === "/auth/setup")
        return Response.json({ state: "complete", password_min_length: 15 });
      if (path === "/auth/csrf")
        return Response.json({ csrf_token: "synthetic-csrf" });
      if (path === "/auth/refresh" && !refreshAvailable)
        return Response.json(
          { error: { code: "UNAUTHENTICATED", message: "请登录" } },
          { status: 401 },
        );
      if (path === "/auth/me") return Response.json(identity);
      if (path === "/auth/me/theme")
        return Response.json({
          revision: 0,
          preferences: ThemeDefaults.preferences,
        });
      if (path === "/system/components?include_async_roles=true")
        return Response.json({
          checked_at: "2026-11-19T00:00:00Z",
          components: [],
        });
      if (path === "/auth/login" || path === "/auth/refresh")
        return Response.json({
          access_token: "test-session",
          token_type: "bearer",
          expires_in: 3600,
          session_expires_at: new Date(Date.now() + 172800000).toISOString(),
          csrf_token: "synthetic-csrf",
          user: identity,
        });
      if (path === "/agents/agent-a") {
        if (method === "PATCH")
          profile = { ...profile, name: "保存后的名称", revision: 3 };
        return Response.json(profile);
      }
      return Response.json({ items: [], total: 0 });
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

it("真实Agent页签接入共享Tabs，容器缩窄后选中记忆仍在可见区且不写草稿", async () => {
  const observers = new Map<Element, () => void>();
  vi.stubGlobal(
    "ResizeObserver",
    class {
      private target?: Element;
      constructor(private callback: () => void) {}
      observe(target: Element) {
        this.target = target;
        observers.set(target, this.callback);
      }
      disconnect() {
        if (this.target) observers.delete(this.target);
      }
    },
  );
  let width = 1000;
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(
    function (this: HTMLElement) {
      if (this.getAttribute("role") === "tablist")
        return new DOMRect(0, 0, width, 40);
      if (this.getAttribute("role") === "tab" && this.textContent === "记忆")
        return new DOMRect(600, 0, 80, 40);
      return new DOMRect(0, 0, 80, 40);
    },
  );
  const { user } = mount("/agents/agent-a/edit");
  await screen.findByLabelText("名称");
  const memory = screen.getByRole("tab", { name: "记忆" });
  await user.click(memory);
  expect(memory).toHaveAttribute("aria-selected", "true");
  expect(screen.getByLabelText("复用同会话上下文和工作区")).toBeInTheDocument();
  const list = screen.getByRole("tablist", { name: "Agent 配置" });
  expect(list.scrollLeft).toBe(0);
  width = 220;
  act(() => observers.get(list)?.());
  expect(list.scrollLeft).toBe(460);
  expect(memory).toHaveFocus();
  expect(
    requests
      .filter((request) => !request.path.startsWith("/auth/"))
      .every((request) => request.method === "GET"),
  ).toBe(true);
});
function mount(path: string, signedIn = true) {
  refreshAvailable = signedIn;
  // 编辑器已移出产品路由；保留独立测试夹具验证共享壳层的草稿保护与身份失效。
  const routes = applicationRoutes();
  function installEditorFixture(items: RouteObject[]) {
    for (const item of items) {
      if (item.path === "/agents/:id/edit") item.element = <AgentEditPage />;
      if (item.children) installEditorFixture(item.children);
    }
  }
  if (path.endsWith("/edit")) installEditorFixture(routes);
  const router = createMemoryRouter(routes, {
    initialEntries: [path],
  });
  const view = render(
    <StrictMode>
      <RouterProvider router={router} />
    </StrictMode>,
  );
  return { ...view, router, user: userEvent.setup() };
}

it("直接进入组件状态并从管理 API 读取检查结果", async () => {
  const { router } = mount("/system/components");
  expect(await screen.findByText("未收到组件检查结果")).toBeInTheDocument();
  expect(router.state.location.pathname).toBe("/system/components");
  const link = screen.getByRole("link", { name: "组件状态" });
  expect(link).toHaveAttribute("href", "/system/components");
  expect(link).toHaveAttribute("aria-current", "page");
  expect(fetch).toHaveBeenCalledWith(
    "/admin/platform/system/components?include_async_roles=true",
    expect.objectContaining({ method: "GET" }),
  );
});

it("未登录深链接先登录，成功后留在原目标且跨模块保留身份", async () => {
  const { router, user } = mount("/runs", false);
  expect(
    await screen.findByRole("heading", { name: "登录管理台" }),
  ).toBeInTheDocument();
  expect(
    requests.filter((request) => !request.path.startsWith("/auth/")),
  ).toHaveLength(0);
  await user.type(screen.getByLabelText("用户名"), "operator");
  await user.type(screen.getByLabelText("密码"), "synthetic-password");
  await user.click(screen.getByRole("button", { name: "登录工作空间" }));
  expect(
    await screen.findByRole("heading", { name: "运行列表内容" }),
  ).toBeInTheDocument();
  expect(router.state.location.pathname).toBe("/runs");
  await user.click(screen.getByRole("link", { name: "工作流列表" }));
  expect(
    await screen.findByRole("heading", { name: "策略列表内容" }),
  ).toBeInTheDocument();
  // StrictMode 可以取消并再次读取安装和主题；认证流程只提交一次登录。
  expect(requests).toContainEqual({ path: "/auth/setup", method: "GET" });
  const loginAt = requests.findIndex(
    (request) => request.path === "/auth/login",
  );
  const themeReads = requests.filter(
    (request) => request.path === "/auth/me/theme",
  );
  expect(themeReads.length).toBeGreaterThan(0);
  expect(
    themeReads.every(
      (request) =>
        request.method === "GET" && requests.indexOf(request) > loginAt,
    ),
  ).toBe(true);
  expect(
    requests.filter(
      (request) =>
        request.path.startsWith("/auth/") &&
        !["/auth/setup", "/auth/me/theme"].includes(request.path),
    ),
  ).toEqual([
    { path: "/auth/csrf", method: "GET" },
    { path: "/auth/refresh", method: "POST" },
    { path: "/auth/csrf", method: "GET" },
    { path: "/auth/login", method: "POST" },
  ]);
  expect(screen.getByText("operator")).toBeInTheDocument();
});

it("默认工作台、未知路由及全部资源路由保留同一个身份上下文", async () => {
  const { router, user } = mount("/");
  expect(
    await screen.findByRole("heading", { name: "工作台" }),
  ).toBeInTheDocument();
  expect(router.state.location.pathname).toBe("/");
  expect(router.state.historyAction).toBe("POP");
  const initialIdentityRequests = requests.filter(
    (request) => request.path === "/auth/refresh",
  ).length;
  expect(initialIdentityRequests).toBeGreaterThan(0);
  for (const kind of ["model-connections", "mcp-connections", "skills"]) {
    await act(() => router.navigate(`/${kind}`));
    expect(
      await screen.findByRole("heading", { name: `资源 ${kind}` }),
    ).toBeInTheDocument();
  }
  await act(() => router.navigate("/not-a-page"));
  expect(
    screen.getByRole("heading", { name: "页面不存在" }),
  ).toBeInTheDocument();
  await user.click(screen.getByRole("link", { name: "返回Workflow" }));
  expect(
    await screen.findByRole("heading", { name: "策略列表内容" }),
  ).toBeInTheDocument();
  expect(
    requests.filter((request) => request.path === "/auth/refresh"),
  ).toHaveLength(initialIdentityRequests);
});

it("真实Agent编辑通过侧栏离开时，取消保留草稿且确认不写后端", async () => {
  const { router, user } = mount("/agents/agent-a/edit");
  const input = await screen.findByLabelText("名称");
  await user.clear(input);
  await user.type(input, "仍未保存的修改");
  await user.click(screen.getByRole("button", { name: "高级能力" }));
  const link = screen.getByRole("link", { name: "运行与追踪" });
  await user.click(link);
  const dialog = screen.getByRole("alertdialog");
  expect(dialog).toHaveTextContent("原配置名称");
  await user.click(within(dialog).getByRole("button", { name: "继续编辑" }));
  expect(input).toHaveValue("仍未保存的修改");
  expect(router.state.location.pathname).toBe("/agents/agent-a/edit");
  await user.click(link);
  await user.click(screen.getByRole("button", { name: "放弃修改并离开" }));
  expect(
    await screen.findByRole("heading", { name: "运行列表内容" }),
  ).toBeInTheDocument();
  expect(
    requests
      .filter((request) => !request.path.startsWith("/auth/"))
      .every((request) => request.method === "GET"),
  ).toBe(true);
});

it("真实Agent保存并权威重读后留在编辑页，主动离开不携带旧dirty", async () => {
  const { user } = mount("/agents/agent-a/edit");
  const input = await screen.findByLabelText("名称");
  await user.clear(input);
  await user.type(input, "保存后的名称");
  await user.click(screen.getByRole("button", { name: "保存草稿" }));
  expect(
    await screen.findByRole("heading", { name: "编辑 保存后的名称" }),
  ).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "高级能力" }));
  await user.click(screen.getByRole("link", { name: "运行与追踪" }));
  expect(
    await screen.findByRole("heading", { name: "运行列表内容" }),
  ).toBeInTheDocument();
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  expect(requests.filter((request) => request.method === "PATCH")).toHaveLength(
    1,
  );
});

it("身份失效可以立即卸载受保护编辑器，清除浮层隔离且不执行待确认导航", async () => {
  const { router, user } = mount("/agents/agent-a/edit");
  await user.type(await screen.findByLabelText("名称"), "修改");
  await user.click(screen.getByRole("button", { name: "高级能力" }));
  await user.click(screen.getByRole("link", { name: "运行与追踪" }));
  expect(screen.getByRole("alertdialog")).toBeInTheDocument();
  act(() => window.dispatchEvent(new Event("auth-expired")));
  expect(
    await screen.findByRole("heading", { name: "登录管理台" }),
  ).toBeInTheDocument();
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  expect(document.body.style.overflow).not.toBe("hidden");
  expect(api.token).toBeNull();
  expect(router.state.location.pathname).toBe("/agents/agent-a/edit");
});
