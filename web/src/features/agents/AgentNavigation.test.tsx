import { agentMessagePageFixture } from "../../test-support/agentMessagePage";
import { chooseSelect, findSelectOption } from "../../test-support/select";
/** 列表直达区域必须可用；正式对话固定发布模式，原调试和未保存保护不变。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act,
  cleanup,
  fireEvent,
  screen,
  waitFor } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { AgentsPage } from "./AgentsPage";
import { AgentEditPage } from "./AgentEditPage";
import { AgentDetail } from "./AgentDetail";
import { defaultConfig, agentConfigSchema, type Agent } from "./types";

const access = vi.hoisted(() => ({ permissions: ["read", "edit", "execute"] }));
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "user", tenant_id: "tenant" },
    can: (permission: string) => access.permissions.includes(permission),
  }),
}));
vi.mock("./useAgentEvents", () => ({
  useAgentEvents: () => ({ events: [], error: "", connected: false }),
}));
vi.mock("./AgentThreadPurge", () => ({ AgentThreadPurge: () => null }));
let agent: Agent;
let writes: Record<string, unknown>[];
beforeEach(() => {
  sessionStorage.clear();
  access.permissions = ["read", "edit", "execute"];
  agent = {
    id: "p",
    name: "已发布工作台",
    enabled: true,
    revision: 2,
    active_revision: 1,
    execution_available: true,
    config: defaultConfig(),
  };
  writes = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      if (url === "/admin/platform/agent-threads" && options?.method === "POST") {
        writes.push(JSON.parse(String(options.body)));
        return Response.json({
          id: "thread",
          profile_id: "p",
          title: "正式会话",
          active_run_id: null,
          profile_revision: 1,
          input_mode: "text",
        });
      }
      if (/\/versions\/\d+$/.test(url))
        return Response.json({
          revision: Number(url.split("/").at(-1)),
          published: true,
          config: agent.config,
        });
      if (url.endsWith("/messages") && options?.method === "POST")
        return Response.json({ id: "run", status: "QUEUED" });
      if (url.includes("/versions?"))
        return Response.json({ items: [], total: 0 });
      if (url.startsWith("/admin/platform/agents?"))
        return Response.json({ items: [agent], total: 100 });
      if (url === "/admin/platform/agents/p") return Response.json(agent);
      if (new URL(url, "http://localhost").pathname.endsWith("/messages/page"))
        return Response.json(
          agentMessagePageFixture({ items: [], total: 0 }, url),
        );
      if (
        url.includes("/runs?") ||
        url.includes("/agent-threads?") ||
        url.endsWith("/messages")
      )
        return Response.json({ items: [], total: 0 });
      throw new Error(`未声明请求 ${url}`);
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  sessionStorage.clear();
});
function mount(path: string | string[]) {
  const router = createMemoryRouter(
    [
      { path: "/agents", element: <AgentsPage /> },
      { path: "/agents/:id", element: <AgentDetail /> },
      { path: "/agents/:id/edit", element: <AgentEditPage /> },
    ],
    {
      initialEntries: typeof path === "string" ? [path] : path,
    },
  );
  render(<RouterProvider router={router} />);
  return router;
}

it.each(["/agents/p", "/agents/p/edit"])(
  "已删Agent的%s保留可读入口，禁止编辑或开始新对话",
  async (path) => {
    agent = { ...agent, deleted_at: "2026-10-27T11:00:00Z" };
    mount(path);
    await screen.findByRole("heading", { name: "已发布工作台" });
    expect(
      screen.queryByRole("link", { name: "编辑配置" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByLabelText("名称")).not.toBeInTheDocument();
    if (path.endsWith("/edit"))
      expect(screen.getByRole("status")).toHaveTextContent("此Agent已删除");
    else {
      expect(screen.getByText("已删除")).toBeVisible();
      expect(screen.getByRole("switch")).toBeDisabled();
      fireEvent.click(screen.getByRole("tab", { name: "对话" }));
      expect(screen.queryByLabelText("消息")).not.toBeInTheDocument();
    }
    expect(writes).toHaveLength(0);
  },
);

it("同对象POP隐藏聊天全部Portal但保留消息与设置，前进恢复原抽屉", async () => {
  const original = fetch;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      if (input.includes("/agent-threads?"))
        return Response.json({
          items: [
            {
              id: "thread",
              profile_id: "p",
              title: "正式会话",
              active_run_id: null,
              profile_revision: 1,
            },
          ],
          total: 1,
        });
      return original(input, options);
    }),
  );
  const router = mount("/agents/p");
  fireEvent.click(await screen.findByRole("tab", { name: "对话" }));
  await chooseSelect(screen.getByLabelText("会话"), "正式会话");
  const message = screen.getByLabelText("消息");
  fireEvent.change(message, { target: { value: "跨视图保留的消息" } });
  const settings = screen.getByRole("button", { name: "会话与设置" });
  fireEvent.click(settings);
  const drawer = screen.getByRole("dialog", { name: "会话与设置" });
  await act(async () => {
    await router.navigate(-1);
  });
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(document.body.style.overflow).toBe("");
  expect(message).toHaveValue("跨视图保留的消息");
  await act(async () => {
    await router.navigate(1);
  });
  expect(screen.getByRole("dialog", { name: "会话与设置" })).toBe(drawer);
  fireEvent.click(screen.getByRole("button", { name: "关闭侧栏" }));
  expect(screen.getByLabelText("消息")).toBe(message);
  expect(message).toHaveValue("跨视图保留的消息");
  expect(writes).toHaveLength(0);
});

it("列表进入对话真实选中会话区，新建会话不携带草稿debug_revision", async () => {
  mount("/agents");
  fireEvent.click(await screen.findByRole("link", { name: "进入对话" }));
  const create = await screen.findByRole("button", { name: "新建会话" });
  expect(screen.getByRole("tab", { name: "对话" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  fireEvent.click(screen.getByRole("button", { name: "会话与设置" }));
  expect(
    screen.getByRole("checkbox", { name: "固定调试修订 r2" }),
  ).not.toBeChecked();
  fireEvent.click(screen.getByRole("button", { name: "关闭侧栏" }));
  fireEvent.click(create);
  expect(writes).toHaveLength(0);
  fireEvent.change(screen.getByLabelText("消息"), {
    target: { value: "正式首条消息" },
  });
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "发送" })).toBeEnabled(),
  );
  fireEvent.click(screen.getByRole("button", { name: "发送" }));
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(writes[0]).toMatchObject({ profile_id: "p" });
  expect(writes[0]).not.toHaveProperty("debug_revision");
});

it("版本详情随同对象POP停用，前进恢复所选修订且不重读目录", async () => {
  const original = fetch;
  let versionReads = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      if (url.includes("/versions?")) {
        versionReads++;
        return Response.json({
          items: [
            {
              revision: 2,
              digest: "fixed-digest",
              published: false,
              config: { instructions: "固定版本正文" },
            },
          ],
          total: 1,
        });
      }
      return original(url, options);
    }),
  );
  const router = mount(["/agents/p", "/agents/p?view=versions"]);
  fireEvent.click(await screen.findByRole("button", { name: "查看配置" }));
  const detail = screen.getByRole("dialog", { name: "修订 2 原始配置" });
  await act(async () => {
    await router.navigate(-1);
  });
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(document.body.style.overflow).toBe("");
  await act(async () => {
    await router.navigate(1);
  });
  expect(screen.getByRole("dialog", { name: "修订 2 原始配置" })).toBe(detail);
  expect(versionReads).toBe(1);
});

it("目录启停提交后刷新失败保留确认和原因，同次重试仅GET且错误只显示一次", async () => {
  const original = fetch;
  let stateWrites = 0;
  let failRead = true;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      if (url === "/admin/platform/agents/p/enabled" && options?.method === "POST") {
        stateWrites++;
        return Response.json({ ...agent, enabled: false, revision: 3 });
      }
      if (url.startsWith("/admin/platform/agents?") && stateWrites && failRead)
        throw new TypeError("目录刷新失败");
      return original(url, options);
    }),
  );
  mount("/agents");
  fireEvent.click(
    await screen.findByRole("switch", { name: "已发布工作台启用状态" }),
  );
  fireEvent.change(screen.getByLabelText("启停原因"), {
    target: { value: "暂停新增决策评估" },
  });
  fireEvent.click(screen.getByRole("button", { name: "确认停用" }));
  await screen.findByText(/操作已提交，但状态刷新失败/);
  expect(
    screen.getByRole("alertdialog", { name: "停用 Agent" }),
  ).toBeInTheDocument();
  expect(screen.getByLabelText("启停原因")).toHaveValue("暂停新增决策评估");
  expect(screen.getAllByText(/目录刷新失败/)).toHaveLength(1);
  failRead = false;
  fireEvent.click(screen.getByRole("button", { name: "确认停用" }));
  await waitFor(() =>
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
  );
  expect(stateWrites).toBe(1);
});

it("配置编辑调试入口固定当前草稿修订", async () => {
  mount("/agents/p/edit");
  fireEvent.click(await screen.findByRole("tab", { name: "调试" }));
  fireEvent.click(screen.getByRole("button", { name: "会话与设置" }));
  expect(
    screen.getByRole("checkbox", { name: "固定调试修订 r2" }),
  ).toBeChecked();
  fireEvent.click(screen.getByRole("button", { name: "关闭侧栏" }));
  fireEvent.click(screen.getByRole("button", { name: "新建会话" }));
  expect(writes).toHaveLength(0);
  fireEvent.change(screen.getByLabelText("消息"), {
    target: { value: "草稿首条调试" },
  });
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "发送" })).toBeEnabled(),
  );
  fireEvent.click(screen.getByRole("button", { name: "发送" }));
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(writes[0]).toMatchObject({ profile_id: "p", debug_revision: 2 });
});

it("列表运行历史直达后真实展开本人历史，并请求服务端分页", async () => {
  const router = mount("/agents");
  fireEvent.click(await screen.findByRole("button", { name: "查看运行历史" }));
  await screen.findByText("当前筛选下没有本人的运行，可调整状态或固定修订。");
  expect(new URLSearchParams(router.state.location.search).get("view")).toBe(
    "runs",
  );
  expect(screen.getByLabelText("本人运行历史工作区")).toHaveFocus();
  expect(screen.getByRole("tab", { name: "本人运行" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
});

it.each(["disabled", "unpublished", "no-execute"])(
  "%s 时列表无对话入口，直接URL也不能启动会话",
  async (boundary) => {
    if (boundary === "disabled") agent.enabled = false;
    if (boundary === "unpublished") agent.active_revision = null;
    if (boundary === "no-execute") access.permissions = ["read", "edit"];
    const router = mount("/agents");
    await screen.findByText("已发布工作台");
    expect(
      screen.queryByRole("link", { name: "进入对话" }),
    ).not.toBeInTheDocument();
    await act(async () => {
      await router.navigate("/agents/p?view=conversation");
    });
    await screen.findByText(
      "当前配置不可进入正式对话：需要执行权限、已启用配置和已发布修订。",
    );
    expect(
      screen.queryByRole("button", { name: "新建会话" }),
    ).not.toBeInTheDocument();
    expect(writes).toHaveLength(0);
  },
);

it("同路径切换URL选区仍由未保存保护拦截，取消后草稿不丢失", async () => {
  const router = mount("/agents/p/edit");
  fireEvent.change(await screen.findByLabelText("名称"), {
    target: { value: "未保存名称" },
  });
  await act(async () => {
    await router.navigate("/agents/p?view=runs");
  });
  await screen.findByRole("alertdialog", { name: "离开前放弃未保存的修改？" });
  fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(screen.getByLabelText("名称")).toHaveValue("未保存名称");
  expect(router.state.location.search).toBe("");
});

it("同Agent切query视图保留消息与聊天实例；编辑、换对象和POP离页仍确认", async () => {
  const original = fetch;
  const threadReads = vi.fn();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      if (url.includes("/agent-threads?")) {
        threadReads();
        return Response.json({
          items: [
            {
              id: "thread",
              profile_id: "p",
              title: "当前会话",
              active_run_id: null,
              profile_revision: 1,
            },
          ],
          total: 1,
        });
      }
      return original(url, options);
    }),
  );
  const router = mount(["/agents?page=2", "/agents/p?view=conversation"]);
  await findSelectOption("会话", "当前会话");
  await chooseSelect(screen.getByLabelText("会话"), "当前会话");
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "发送" })).toBeEnabled(),
  );
  const composer = screen.getByLabelText("消息");
  fireEvent.change(composer, { target: { value: "保留未发消息" } });
  const reads = threadReads.mock.calls.length;
  fireEvent.click(screen.getByRole("tab", { name: "本人运行" }));
  await screen.findByText("当前筛选下没有本人的运行，可调整状态或固定修订。");
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("tab", { name: "概览" }));
  fireEvent.click(screen.getByRole("tab", { name: "对话" }));
  expect(screen.getByLabelText("消息")).toBe(composer);
  expect(composer).toHaveValue("保留未发消息");
  expect(threadReads).toHaveBeenCalledTimes(reads);
  for (const next of [
    "/agents/q?view=conversation",
    "/agents/p?view=configuration",
  ]) {
    await act(() => router.navigate(next));
    expect(router.state.blockers.size).toBe(1);
    fireEvent.click(await screen.findByRole("button", { name: "继续编辑" }));
    expect(composer).toHaveValue("保留未发消息");
  }
  await act(() => router.navigate(-4));
  fireEvent.click(await screen.findByRole("button", { name: "继续编辑" }));
  expect(composer).toHaveValue("保留未发消息");
  await act(() => router.navigate(-4));
  fireEvent.click(screen.getByRole("button", { name: "放弃修改并离开" }));
  await waitFor(() => expect(router.state.location.pathname).toBe("/agents"));
  expect(router.state.location.search).toBe("?page=2");
  expect(router.state.historyAction).toBe("POP");
});

it("默认详情只读，旧configuration入口进入完整编辑页", async () => {
  const router = mount("/agents/p");
  await screen.findByText("配置概览");
  expect(screen.queryByLabelText("名称")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("link", { name: "编辑配置" }));
  await screen.findByLabelText("名称");
  expect(router.state.location.pathname).toBe("/agents/p/edit");
  await act(async () => {
    await router.navigate(
      "/agents/p?view=configuration&returnTo=%2Fagents%3Fpage%3D3",
    );
  });
  await waitFor(() =>
    expect(router.state.location.pathname).toBe("/agents/p/edit"),
  );
  expect(
    new URLSearchParams(router.state.location.search).get("returnTo"),
  ).toBe("/agents?page=3");
});

it("目录创建弹窗取消零写入，创建后定位完整编辑页并保留来源页码", async () => {
  const original = fetch;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      if (url === "/admin/platform/agents" && options?.method === "POST") {
        writes.push(JSON.parse(String(options.body)));
        return Response.json({ ...agent, id: "new" });
      }
      if (url === "/admin/platform/agents/new")
        return Response.json({ ...agent, id: "new" });
      return original(url, options);
    }),
  );
  const router = mount("/agents?page=3");
  await screen.findByText("已发布工作台");
  expect(screen.queryByLabelText("名称")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "新建 Agent" }));
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  expect(writes).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: "新建 Agent" }));
  fireEvent.change(screen.getByLabelText("名称"), {
    target: { value: "新工作台" },
  });
  fireEvent.submit(screen.getByLabelText("名称").closest("form")!);
  await waitFor(() =>
    expect(router.state.location.pathname).toBe("/agents/new/edit"),
  );
  expect(
    new URLSearchParams(router.state.location.search).get("returnTo"),
  ).toBe("/agents?page=3");
  expect(writes).toHaveLength(1);
});

it("未应用JSON在切页签后保留，并由单一路由保护拦截离开", async () => {
  const router = mount("/agents/p/edit");
  fireEvent.click(await screen.findByRole("tab", { name: "提示词" }));
  expect(screen.getByLabelText("输入 JSON Schema")).not.toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "输入结构约束" }));
  fireEvent.change(screen.getByLabelText("输入 JSON Schema"), {
    target: { value: "{ invalid" },
  });
  fireEvent.click(screen.getByRole("button", { name: "输入结构约束" }));
  fireEvent.click(screen.getByRole("tab", { name: "基本信息" }));
  await act(async () => {
    await router.navigate("/agents");
  });
  await screen.findByRole("alertdialog", { name: "离开前放弃未保存的修改？" });
  expect(router.state.blockers.size).toBe(1);
  fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
  fireEvent.click(screen.getByRole("tab", { name: "提示词" }));
  fireEvent.click(screen.getByRole("button", { name: "输入结构约束" }));
  expect(screen.getByLabelText("输入 JSON Schema")).toBeVisible();
  expect(screen.getByLabelText("输入 JSON Schema")).toHaveValue("{ invalid");
});

it("保存成功但权威重读失败只重读，保留单次PATCH并在当前编辑页解除dirty", async () => {
  let saved = false;
  let failRead = true;
  const original = fetch;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      if (url === "/admin/platform/agents/p" && options?.method === "PATCH") {
        saved = true;
        writes.push(JSON.parse(String(options.body)));
        return Response.json({ ...agent, name: "新名称", revision: 3 });
      }
      if (url === "/admin/platform/agents/p" && saved && failRead)
        throw new TypeError("权威读取失败");
      return original(url, options);
    }),
  );
  const router = mount("/agents/p/edit?returnTo=%2Fagents%3Fpage%3D2");
  fireEvent.change(await screen.findByLabelText("名称"), {
    target: { value: "新名称" },
  });
  fireEvent.click(screen.getByRole("button", { name: "保存草稿" }));
  await screen.findByText(/操作已提交，但状态刷新失败/);
  expect(screen.getByLabelText("名称")).toHaveValue("新名称");
  expect(writes).toHaveLength(1);
  failRead = false;
  fireEvent.click(screen.getByRole("button", { name: "重新读取已保存配置" }));
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "保存草稿" })).toBeDisabled(),
  );
  expect(router.state.location.pathname).toBe("/agents/p/edit");
  expect(screen.getByLabelText("名称")).toHaveValue("新名称");
  expect(writes).toHaveLength(1);
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  await act(() => router.navigate("/agents"));
  await screen.findByRole("heading", { name: "Agent 管理" });
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
});

it("Skill选择层取消不改配置，应用后仍由配置保存的dirty保护", async () => {
  const original = fetch;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      if (url.startsWith("/admin/platform/skills?"))
        return Response.json({
          items: [{ id: "s", name: "分析方法", revision: 2, enabled: true }],
          total: 1,
        });
      return original(url, options);
    }),
  );
  const router = mount("/agents/p/edit");
  fireEvent.click(await screen.findByRole("tab", { name: "技能" }));
  expect(screen.queryByLabelText("选择已登记 Skill")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "调整技能绑定" }));
  await findSelectOption("选择已登记 Skill", "分析方法 · r2");
  await chooseSelect(
    screen.getByLabelText("选择已登记 Skill"),
    "分析方法 · r2",
  );
  fireEvent.click(screen.getByRole("button", { name: "添加 Skill" }));
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  fireEvent.click(await screen.findByRole("button", { name: "继续编辑" }));
  expect(screen.getByRole("dialog", { name: "技能绑定" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "应用选择" }));
  expect(
    screen.getByText("已绑定 1 项，保留固定修订与顺序。"),
  ).toBeInTheDocument();
  expect(writes).toHaveLength(0);
  await act(async () => {
    await router.navigate("/agents");
  });
  await screen.findByRole("alertdialog", { name: "离开前放弃未保存的修改？" });
  expect(router.state.blockers.size).toBe(1);
});

it.each(["启停原因", "复制名称", "复制修订"])(
  "仅%s也接入目录单一POP保护，取消保稿且不写入",
  async (source) => {
    const original = fetch;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, options?: RequestInit) => {
        if (url.includes("/agents/p/versions?"))
          return Response.json({
            items: [{ revision: 2, digest: "a".repeat(64), published: true }],
            total: 1,
          });
        return original(url, options);
      }),
    );
    const router = mount(["/agents/p", "/agents"]);
    if (source === "启停原因")
      fireEvent.click(
        await screen.findByRole("switch", { name: "已发布工作台启用状态" }),
      );
    else {
      fireEvent.click(await screen.findByRole("button", { name: "复制" }));
    }
    if (source === "复制修订")
      await chooseSelect("复制来源修订", "r2 · 曾发布");
    else
      fireEvent.change(
        screen.getByLabelText(
          source === "启停原因" ? "启停原因" : "新 Agent 名称",
        ),
        { target: { value: "尚未提交的本地输入" } },
      );
    await act(() => router.navigate(-1));
    await screen.findByRole("alertdialog", {
      name: "离开前放弃未保存的修改？",
    });
    expect(router.state.blockers.size).toBe(1);
    fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
    if (source !== "复制修订")
      expect(
        screen.getByLabelText(
          source === "启停原因" ? "启停原因" : "新 Agent 名称",
        ),
      ).toHaveValue("尚未提交的本地输入");
    else
      expect(
        screen.getByRole("combobox", { name: "复制来源修订" }),
      ).toHaveTextContent("r2 · 曾发布");
    expect(writes).toHaveLength(0);
  },
);

it("详情启停原因也通过已有单一Guard保护POP", async () => {
  const router = mount(["/agents", "/agents/p"]);
  fireEvent.click(
    await screen.findByRole("switch", { name: "已发布工作台启用状态" }),
  );
  fireEvent.change(screen.getByLabelText("启停原因"), {
    target: { value: "待核对的停用原因" },
  });
  await act(() => router.navigate(-1));
  await screen.findByRole("alertdialog", { name: "离开前放弃未保存的修改？" });
  expect(router.state.blockers.size).toBe(1);
  fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(screen.getByLabelText("启停原因")).toHaveValue("待核对的停用原因");
  expect(writes).toHaveLength(0);
});

it("旧配置元数据可读但不能编辑、启用或进入正式对话，没有迁移入口", async () => {
  const original = fetch;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) =>
      url === "/admin/platform/agents/p"
        ? Response.json({
            ...agent,
            enabled: false,
            schema_version: 2,
            execution_available: false,
            config: { ...agent.config, schema_version: 2 },
          })
        : original(url, options),
    ),
  );
  mount("/agents/p");
  await screen.findByRole("heading", { name: "已发布工作台" });
  expect(
    screen.queryByRole("link", { name: "编辑配置" }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "迁移配置协议" }),
  ).not.toBeInTheDocument();
  expect(
    screen.getByRole("switch", { name: "已发布工作台启用状态" }),
  ).toBeDisabled();
  fireEvent.click(screen.getByRole("tab", { name: "对话" }));
  expect(screen.getByText(/当前配置不可进入正式对话/)).toBeVisible();
  expect(writes).toHaveLength(0);
});

it("在对话卡片指定审核记录后保护返回导航并保留输入", async () => {
  const original = fetch;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      if (url.includes("/agent-threads?"))
        return Response.json({
          items: [
            {
              id: "waiting",
              profile_id: "p",
              title: "等待审核的会话",
              active_run_id: "run",
              profile_revision: 1,
            },
          ],
          total: 1,
        });
      if (url === "/admin/platform/agent-runs/run")
        return Response.json({
          id: "run",
          status: "WAITING_APPROVAL",
          writer_stopped: true,
          pending_approval: {
            attempt: 1,
            actions: [{ name: "rules_publish", args: { change_id: "change" } }],
          },
        });
      if (url.includes("/agents/p/versions?"))
        return Response.json({ items: [], total: 0 });
      return original(url, options);
    }),
  );
  const router = mount(["/agents", "/agents/p?view=conversation"]);
  await chooseSelect("会话", "等待审核的会话");
  fireEvent.click(await screen.findByRole("button", { name: "指定审核记录" }));
  const label = "审核记录 ID";
  fireEvent.change(screen.getByLabelText(label), {
    target: { value: "review-local" },
  });
  await act(() => router.navigate(-1));
  await screen.findByRole("alertdialog", { name: "离开前放弃未保存的修改？" });
  expect(router.state.blockers.size).toBe(1);
  fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(screen.getByLabelText(label)).toHaveValue("review-local");
  expect(writes).toHaveLength(0);
});

it("新建使用推荐输出预算，历史草稿可保存到新上限并保留独立的运行预算", async () => {
  const created = defaultConfig();
  expect(created.model.max_tokens).toBe(160_000);
  const maximumOutputTokens = 524_288;
  expect(created.memory.context_token_budget).toBeNull();
  expect(created.model.retry.max_retries).toBe(2);
  expect(created.execution.max_tokens).toBe(1000000000);
  agent.config.model.max_tokens = 4096;
  agent.config.memory.context_token_budget = 16000;
  agent.config.execution.max_tokens = 32000;
  const original = fetch;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      if (url === "/admin/platform/agents/p" && options?.method === "PATCH") {
        writes.push(JSON.parse(String(options.body)));
        agent = {
          ...agent,
          revision: 3,
          config: agentConfigSchema.parse(writes.at(-1)?.config),
        };
        return Response.json(agent);
      }
      if (url.startsWith("/admin/platform/model-connections"))
        return Response.json({ items: [], total: 0 });
      return original(url, options);
    }),
  );
  const router = mount("/agents/p/edit");
  await screen.findByLabelText("名称");
  fireEvent.click(screen.getByRole("tab", { name: "模型" }));
  const output = await screen.findByLabelText("最大输出 token");
  expect(output).toHaveValue(4096);
  fireEvent.change(output, {
    target: { value: String(maximumOutputTokens + 1) },
  });
  expect(output).toBeInvalid();
  expect(output).toHaveAccessibleDescription(/请输入.*之间的整数/);
  expect(screen.getByRole("button", { name: "保存草稿" })).toBeDisabled();
  fireEvent.change(output, { target: { value: String(maximumOutputTokens) } });
  expect(output).toBeValid();
  expect(screen.getByRole("button", { name: "保存草稿" })).toBeEnabled();
  expect(screen.getByText(/当前运行总预算低于最大输出预留/)).toBeVisible();
  fireEvent.click(screen.getByRole("tab", { name: "记忆" }));
  const context = await screen.findByLabelText("上下文输入预算（token）");
  expect(context).toHaveValue(16000);
  fireEvent.change(context, { target: { value: "128000" } });
  expect(context).toBeValid();
  fireEvent.click(screen.getByRole("button", { name: "保存草稿" }));
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "保存草稿" })).toBeDisabled(),
  );
  expect(router.state.location.pathname).toBe("/agents/p/edit");
  expect(screen.getByRole("tab", { name: "记忆" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(writes).toHaveLength(1);
  const saved = agentConfigSchema.parse(writes[0]?.config);
  expect(saved.model.max_tokens).toBe(maximumOutputTokens);
  expect(saved.memory.context_token_budget).toBe(128000);
  expect(saved.execution.max_tokens).toBe(32000);
});
