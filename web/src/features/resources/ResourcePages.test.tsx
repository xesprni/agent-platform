import {
  installCodeEditorMeasurements,
  replaceCodeEditorText,
  readCodeEditorText,
} from "../../test-support/codeEditor";
/** 资源真实目录和任务的合成请求交互；不把替身作为供应商、MCP 或 MySQL 验收。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act,
  cleanup,
  fireEvent,
  screen,
  waitFor,
  within } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import userEvent from "@testing-library/user-event";
import { StrictMode } from "react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { ResourcesPage } from "./ResourcesPage";
import {
  ResourceCreatePage,
  ResourceDetailPage,
  ResourceEditPage,
} from "./ResourcePages";
import type { ResourceKind } from "./types";
installCodeEditorMeasurements();
const identity = vi.hoisted(() => ({
  permissions: ["read", "connections.manage", "edit"],
  id: "u",
  listeners: new Set<() => void>(),
}));
vi.mock("../auth/AuthProvider", async () => {
  const { useSyncExternalStore } = await import("react");
  return {
    useAuth: () => {
      useSyncExternalStore(
        (listener) => {
          identity.listeners.add(listener);
          return () => {
            identity.listeners.delete(listener);
          };
        },
        () => `${identity.id}:${identity.permissions.join(",")}`,
      );
      return {
        user: {
          id: identity.id,
          tenant_id: "t",
          permissions: identity.permissions,
        },
        can: (permission: string) => identity.permissions.includes(permission),
      };
    },
  };
});
const openRouterPreset = {
  id: "openrouter",
  name: "OpenRouter",
  provider: "openai-compatible",
  base_url: "https://openrouter.ai/api/v1",
  model_hint: "填写模型 ID",
  auth_hint: "填写 API key",
  docs_url: "https://openrouter.ai/docs",
  console_url: null,
  region_hint: null,
  connection_count: 0,
};
const asset = {
  id: "asset",
  name: "生产资源",
  revision: 4,
  enabled: true,
  description: "用途说明",
  content: "# 固定正文\n保留内容",
  provider: "openai",
  base_url: "https://model.example/v1",
  model_ids: ["m1"],
  url: "https://mcp.example",
  transport: "sse",
  allowed_tools: ["lookup"],
  has_credential: true,
};
let requests: {
  path: string;
  method: string;
  body?: Record<string, unknown>;
}[];
let writeFailure: boolean;
let readFailure: boolean;
let saved: boolean;
let delayed: ((value: Response) => void) | undefined;
let delayWrite: boolean;
beforeEach(() => {
  requests = [];
  writeFailure = false;
  readFailure = false;
  saved = false;
  delayed = undefined;
  delayWrite = false;
  identity.permissions = ["read", "connections.manage", "edit"];
  identity.id = "u";
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const method = options?.method ?? "GET";
      requests.push({
        path: `${url.pathname}${url.search}`,
        method,
        body: options?.body ? JSON.parse(String(options.body)) : undefined,
      });
      if (url.pathname.endsWith("/model-providers"))
        return Response.json({ items: [openRouterPreset] });
      if (url.pathname.endsWith("/model-providers/openrouter/models"))
        return Response.json({
          items: [{ id: "vendor/generic", name: "Generic Chat" }],
          total: 1,
        });
      if (method !== "GET") {
        if (delayWrite)
          return new Promise<Response>((resolve) => {
            delayed = resolve;
          });
        if (writeFailure)
          return Response.json(
            { error: { code: "REVISION_CONFLICT", message: "版本冲突" } },
            { status: 409 },
          );
        if (url.pathname.endsWith("/model-connections/asset/test"))
          return Response.json({
            status: "SUCCEEDED",
            model_id: "m1",
            model_ids: ["m1"],
            latency_ms: 32,
          });
        saved = true;
        if (url.pathname.endsWith("/mcp-connections/asset/test"))
          return Response.json({
            status: "SUCCEEDED",
            tools: [
              {
                name: "lookup",
                description: null,
                inputSchema: { type: "object" },
              },
            ],
          });
        return Response.json({ ...asset, revision: 5 });
      }
      if (url.pathname.endsWith("/version-options"))
        return Response.json({
          items: [
            { revision: 4, digest: "four", created_at: "2026-10-26" },
            { revision: 2, digest: "two", created_at: "2026-10-25" },
          ],
          total: 2,
        });
      if (/\/versions\/\d+$/.test(url.pathname)) {
        const revision = Number(url.pathname.split("/").at(-1));
        return Response.json({
          asset_id: "asset",
          revision,
          digest: `r${revision}`,
          created_at: "2026-10-26",
          config: { content: `固定正文 r${revision}` },
        });
      }
      if (saved && readFailure)
        return Response.json(
          { error: { code: "READ_FAILURE", message: "读取故障" } },
          { status: 503 },
        );
      if (url.pathname.endsWith("/asset"))
        return Response.json({ ...asset, revision: saved ? 5 : 4 });
      return Response.json({ items: [asset], total: 100 });
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
function mount(kind: ResourceKind, path = `/${kind}`, strict = false) {
  const router = createMemoryRouter(
    [
      { path: `/${kind}`, element: <ResourcesPage kind={kind} /> },
      { path: `/${kind}/new`, element: <ResourceCreatePage kind={kind} /> },
      { path: `/${kind}/:id/edit`, element: <ResourceEditPage kind={kind} /> },
      { path: `/${kind}/:id`, element: <ResourceDetailPage kind={kind} /> },
    ],
    { initialEntries: [path] },
  );
  const view = render(
    strict ? (
      <StrictMode>
        <RouterProvider router={router} />
      </StrictMode>
    ) : (
      <RouterProvider router={router} />
    ),
  );
  return { router, ...view };
}
function mockGrafana(
  test: () => Response | Promise<Response>,
  includeCustom = false,
  legacyDescription = false,
  defaultName = "grafana-mcp",
  detailFailure = false,
) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      const path = new URL(String(input), "http://localhost").pathname;
      requests.push({ path, method: options?.method ?? "GET" });
      if (path.endsWith("/default/test")) return test();
      if (path.endsWith("/asset/test"))
        return Response.json({
          status: "SUCCEEDED",
          tools: [
            {
              name: "lookup",
              description: "查询",
              inputSchema: { type: "object" },
            },
          ],
        });
      if (path.endsWith("/default")) {
        if (detailFailure)
          return Response.json(
            {
              error: {
                code: "MCP_DETAIL_UNAVAILABLE",
                message: "详情暂不可用",
              },
            },
            { status: 503 },
          );
        return Response.json({
          name: "grafana-mcp",
          url: "https://grafana.example/mcp",
          transport: "streamable_http",
          authentication: "Bearer",
          timeout_seconds: 30,
          tools: [
            {
              name: "search_dashboards",
              category: "看板",
              summary: "搜索看板",
            },
            {
              name: "query_prometheus",
              category: "指标",
              summary: "执行 PromQL 查询",
            },
          ],
        });
      }
      return Response.json({
        default_mcp: defaultName,
        items: includeCustom
          ? [legacyDescription ? { ...asset, description: null } : asset]
          : [],
        total: includeCustom ? 1 : 0,
      });
    }),
  );
}
it("默认 Grafana 连接独立展示，只有读取权限时无法探测或编辑", async () => {
  identity.permissions = ["read"];
  mockGrafana(() => {
    throw new Error("禁止自动探测");
  });
  mount("mcp-connections");
  expect(await screen.findByText("grafana-mcp")).toBeVisible();
  expect(screen.getByText("https://grafana.example/mcp")).toBeVisible();
  expect(screen.getByText("Bearer · 令牌已配置")).toBeVisible();
  expect(screen.getByText("未测试")).toBeVisible();
  expect(
    screen.queryByRole("button", { name: "测试连接" }),
  ).not.toBeInTheDocument();
  expect(screen.queryByText("暂无自定义 MCP 连接")).not.toBeInTheDocument();
  expect(
    screen.queryByRole("link", { name: /grafana-mcp/ }),
  ).not.toBeInTheDocument();
  expect(screen.queryByText("暂无记录")).not.toBeInTheDocument();
  expect(screen.queryByText("search_dashboards")).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: /查看工具/ }),
  ).not.toBeInTheDocument();
  expect(requests.every((request) => request.method === "GET")).toBe(true);
});
it("旧自定义 MCP 的空说明不会过滤已配置的默认连接", async () => {
  identity.permissions = ["read"];
  mockGrafana(
    () => {
      throw new Error("禁止自动探测");
    },
    true,
    true,
  );
  mount("mcp-connections");
  expect(await screen.findByText("grafana-mcp")).toBeVisible();
  expect(screen.getByText("生产资源")).toBeVisible();
  expect(screen.queryByText("读取资源失败")).not.toBeInTheDocument();
});
it("列表确认默认项后，即使详情失败仍保留默认连接入口", async () => {
  identity.permissions = ["read"];
  mockGrafana(
    () => {
      throw new Error("禁止自动探测");
    },
    false,
    false,
    "grafana-mcp",
    true,
  );
  mount("mcp-connections");
  const card = await screen.findByRole("region", { name: "grafana-mcp" });
  expect(card).toHaveTextContent("默认 MCP 公开详情暂时不可用");
});
it("空白 default_mcp 按未配置处理，不渲染不可用的默认连接卡片", async () => {
  identity.permissions = ["read"];
  mockGrafana(
    () => {
      throw new Error("禁止自动探测");
    },
    false,
    false,
    "   ",
  );
  mount("mcp-connections");
  await waitFor(() => expect(requests.length).toBeGreaterThan(0));
  expect(
    screen.queryByRole("region", { name: "grafana-mcp" }),
  ).not.toBeInTheDocument();
  expect(screen.queryByText("默认 MCP")).not.toBeInTheDocument();
});
it("测试默认连接后按实际可用工具筛选和查看参数，失败时撤下上次成功结果", async () => {
  identity.permissions.push("data.read");
  const user = userEvent.setup();
  const receipt = {
    status: "SUCCEEDED",
    checked_at: "2026-12-17T00:00:00Z",
    duration_ms: 121,
    tools: [
      {
        name: "search_dashboards",
        description: "远端只读说明",
        inputSchema: {
          type: "object",
          properties: { limit: { type: "integer" } },
        },
      },
    ],
  };
  mockGrafana(() =>
    writeFailure
      ? Response.json(
          { error: { code: "MCP_CONNECT_TIMEOUT", message: "初始化连接超时" } },
          { status: 504 },
        )
      : Response.json(receipt),
  );
  mount("mcp-connections", "/mcp-connections", true);
  const testButton = await screen.findByRole("button", { name: "测试连接" });
  expect(screen.queryByText("search_dashboards")).not.toBeInTheDocument();
  expect(screen.queryByRole("searchbox")).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: /查看工具/ }),
  ).not.toBeInTheDocument();
  expect(requests.some((request) => request.method === "POST")).toBe(false);
  await user.click(testButton);
  expect(await screen.findByText("已连通")).toBeVisible();
  expect(screen.queryByText("search_dashboards")).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "查看工具（1）" }));
  const drawer = await screen.findByRole("dialog", {
    name: "grafana-mcp · 工具列表",
  });
  expect(within(drawer).getByText("看板 · 搜索看板")).toBeVisible();
  expect(screen.queryByText("query_prometheus")).not.toBeInTheDocument();
  expect(screen.queryByText("输入参数")).not.toBeInTheDocument();
  await user.click(
    within(drawer).getByRole("button", { name: "search_dashboards" }),
  );
  expect(screen.getAllByRole("dialog")).toHaveLength(1);
  expect(screen.getByRole("dialog")).toHaveTextContent("远端只读说明");
  expect(screen.getByRole("dialog")).toHaveTextContent("输入参数");
  const search = screen.getByRole("searchbox", { name: "搜索工具" });
  await user.type(search, "指标");
  expect(screen.getByText("没有匹配的工具")).toBeVisible();
  await user.clear(search);
  await user.click(screen.getByRole("button", { name: "关闭侧栏" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  writeFailure = true;
  await user.click(testButton);
  expect(await screen.findByText("连接失败")).toBeVisible();
  expect(screen.getByRole("alert")).toHaveTextContent("MCP_CONNECT_TIMEOUT");
  expect(screen.queryByText("已连通")).not.toBeInTheDocument();
  expect(screen.queryByText("search_dashboards")).not.toBeInTheDocument();
  expect(screen.queryByText(/平台许可/)).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: /查看工具/ }),
  ).not.toBeInTheDocument();
  expect(
    requests
      .filter((request) => request.method === "POST")
      .map((request) => request.path),
  ).toEqual(Array(2).fill("/admin/platform/mcp-connections/default/test"));
});
it("探测进行中禁止重复请求，返回空交集时保留连接成功状态", async () => {
  identity.permissions.push("data.read");
  mockGrafana(
    () =>
      new Promise<Response>((resolve) => {
        delayed = resolve;
      }),
  );
  mount("mcp-connections");
  const testButton = await screen.findByRole("button", { name: "测试连接" });
  fireEvent.click(testButton);
  fireEvent.click(testButton);
  expect(testButton).toBeDisabled();
  expect(requests.filter((request) => request.method === "POST")).toHaveLength(
    1,
  );
  await act(async () =>
    delayed?.(
      Response.json({
        status: "SUCCEEDED",
        checked_at: "2026-12-17T00:00:00Z",
        duration_ms: 124,
        tools: [],
      }),
    ),
  );
  expect(await screen.findByText("已连通")).toBeVisible();
  expect(screen.getByText("0 个可用工具")).toBeVisible();
  expect(
    screen.queryByRole("button", { name: /查看工具/ }),
  ).not.toBeInTheDocument();
});
it("按 MCP 独立探测，默认连接超时不影响自定义连接的工具抽屉", async () => {
  identity.permissions.push("data.read");
  mockGrafana(
    () =>
      Response.json(
        { error: { code: "MCP_CONNECT_TIMEOUT", message: "初始化连接超时" } },
        { status: 504 },
      ),
    true,
  );
  const user = userEvent.setup();
  mount("mcp-connections");
  const builtin = within(
    await screen.findByRole("region", { name: "grafana-mcp" }),
  );
  const custom = within(screen.getByRole("region", { name: asset.name }));
  expect(screen.queryByText("lookup")).not.toBeInTheDocument();
  await user.click(custom.getByRole("button", { name: "测试连接" }));
  await user.click(builtin.getByRole("button", { name: "测试连接" }));
  expect(await builtin.findByText("连接失败")).toBeVisible();
  expect(
    builtin.queryByRole("button", { name: /查看工具/ }),
  ).not.toBeInTheDocument();
  expect(custom.getByText("已连通")).toBeVisible();
  await user.click(custom.getByRole("button", { name: "查看工具（1）" }));
  const dialog = await screen.findByRole("dialog", {
    name: "生产资源 · 工具列表",
  });
  expect(within(dialog).getByText("lookup")).toBeVisible();
  expect(screen.queryByText("search_dashboards")).not.toBeInTheDocument();
  expect(
    requests.filter((r) => r.method === "POST").map((r) => r.path),
  ).toEqual([
    "/admin/platform/mcp-connections/asset/test",
    "/admin/platform/mcp-connections/default/test",
  ]);
});
it.each([
  ["model-connections", "创建模型连接"],
  ["mcp-connections", "创建MCP连接"],
  ["skills", "新建技能"],
] as const)(
  "%s 目录无表单、创建取消零写恢复原页，详情默认只读",
  async (kind, createLabel) => {
    const user = userEvent.setup();
    const { router } = mount(kind, `/${kind}?page=3`);
    await screen.findByText("生产资源");
    expect(screen.queryByLabelText("名称")).not.toBeInTheDocument();
    await user.click(screen.getByRole("link", { name: createLabel }));
    expect(
      screen.getByRole("heading", { name: createLabel, level: 1 }),
    ).toBeVisible();
    expect(screen.getByLabelText("名称")).toHaveValue("");
    await user.click(screen.getByRole("button", { name: "取消" }));
    await screen.findByText("生产资源");
    expect(router.state.location.search).toBe("?page=3");
    await user.click(screen.getByRole("link", { name: "生产资源" }));
    await screen.findByRole("heading", { name: "生产资源" });
    expect(screen.queryByLabelText("名称")).not.toBeInTheDocument();
    if (kind === "skills") {
      await user.click(screen.getByRole("tab", { name: "技能内容" }));
      expect(screen.getByRole("heading", { name: "固定正文" })).toBeVisible();
    }
    expect(requests.every((entry) => entry.method === "GET")).toBe(true);
  },
);
it("Skill 正文 dirty 经继续编辑保留，冲突保稿并携带原修订 CAS", async () => {
  writeFailure = true;
  const user = userEvent.setup();
  const { router } = mount("skills", "/skills/asset/edit");
  await replaceCodeEditorText("Skill 正文（Markdown）", "# 我的长正文草稿");
  await user.click(screen.getByRole("button", { name: "取消" }));
  await user.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(readCodeEditorText("Skill 正文（Markdown）")).toBe("# 我的长正文草稿");
  await user.click(screen.getByRole("button", { name: "保存新修订" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "REVISION_CONFLICT",
  );
  expect(router.state.location.pathname).toBe("/skills/asset/edit");
  expect(
    requests.find((entry) => entry.method === "PATCH")?.body,
  ).toMatchObject({ expected_revision: 4, content: "# 我的长正文草稿" });
});
it("密钥是 dirty 输入，放弃离开零写且再次进入不回显", async () => {
  const user = userEvent.setup();
  const { router } = mount(
    "model-connections",
    "/model-connections/asset/edit",
  );
  fireEvent.change(await screen.findByLabelText(/API key/), {
    target: { value: "new-secret" },
  });
  await user.click(screen.getByRole("button", { name: "取消" }));
  await user.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(screen.getByLabelText(/API key/)).toHaveValue("new-secret");
  await user.click(screen.getByRole("button", { name: "取消" }));
  await user.click(screen.getByRole("button", { name: "放弃修改并离开" }));
  await waitFor(() =>
    expect(router.state.location.pathname).toBe("/model-connections/asset"),
  );
  await user.click(await screen.findByRole("link", { name: "编辑配置" }));
  expect(await screen.findByLabelText(/API key/)).toHaveValue("");
  expect(requests.every((entry) => entry.method === "GET")).toBe(true);
});
it("MCP 空白名单和新密钥同次提交；读取失败只重读并清理秘密", async () => {
  const user = userEvent.setup();
  const { router } = mount("mcp-connections", "/mcp-connections/asset/edit");
  fireEvent.change(await screen.findByRole("textbox", { name: /^允许工具/ }), {
    target: { value: "" },
  });
  fireEvent.change(screen.getByLabelText(/Bearer token/), {
    target: { value: "new-token" },
  });
  readFailure = true;
  await user.click(screen.getByRole("button", { name: "保存新修订" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "操作已提交，但状态刷新失败",
  );
  expect(screen.getByLabelText(/Bearer token/)).toHaveValue("");
  readFailure = false;
  await user.click(screen.getByRole("button", { name: "重新读取已保存对象" }));
  await waitFor(() =>
    expect(router.state.location.pathname).toBe("/mcp-connections/asset"),
  );
  const writes = requests.filter((entry) => entry.method !== "GET");
  expect(writes).toHaveLength(1);
  expect(writes[0].body).toMatchObject({
    expected_revision: 4,
    allowed_tools: [],
    credential: { bearer_token: "new-token" },
  });
});
it("模型创建写入成功后刷新失败不重复创建，保留来源", async () => {
  readFailure = true;
  const user = userEvent.setup();
  const { router } = mount(
    "model-connections",
    "/model-connections/new?returnTo=%2Fmodel-connections%3Fpage%3D2",
  );
  for (const [label, value] of [
    ["名称", "新模型"],
    ["API Base URL", "https://model.example/v1"],
    ["模型 ID（逗号分隔）", "m1"],
    ["API key", "new-key"],
  ])
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  await user.click(screen.getByRole("button", { name: "创建模型连接" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "操作已提交，但状态刷新失败",
  );
  expect(screen.getByLabelText("API key")).toHaveValue("");
  readFailure = false;
  await user.click(screen.getByRole("button", { name: "重新读取已保存对象" }));
  await waitFor(() =>
    expect(router.state.location.pathname).toBe("/model-connections/asset"),
  );
  expect(requests.filter((entry) => entry.method === "POST")).toHaveLength(1);
  await user.click(screen.getByRole("link", { name: "返回" }));
  await waitFor(() => expect(router.state.location.search).toBe("?page=2"));
});
it("资源 Toggle 成功后读取失败只重读且携带真实修订 CAS", async () => {
  const user = userEvent.setup();
  mount("skills");
  await screen.findByRole("button", { name: /^停止 / });
  readFailure = true;
  await user.click(
    screen.getByRole("button", { name: /^停止 /, hidden: true }),
  );
  await user.click(screen.getByRole("button", { name: "确认停止" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "操作已提交，但状态刷新失败",
  );
  expect(screen.getAllByRole("alert")).toHaveLength(1);
  expect(
    screen.getByRole("button", { name: /^停止 /, hidden: true }),
  ).toHaveTextContent("停止");
  expect(
    screen.getByRole("button", { name: /^停止 /, hidden: true }),
  ).toBeDisabled();
  readFailure = false;
  await user.click(screen.getByRole("button", { name: "取消" }));
  await user.click(screen.getByRole("button", { name: "重新读取状态" }));
  expect(requests.filter((entry) => entry.method === "PATCH")).toHaveLength(1);
  expect(requests.find((entry) => entry.method === "PATCH")?.body).toEqual({
    expected_revision: 4,
    enabled: false,
  });
});

it("编辑启停变化必须确认，取消保留完整表单不写入", async () => {
  const user = userEvent.setup();
  mount("skills", "/skills/asset/edit");
  await screen.findByLabelText("名称");
  await user.click(screen.getByRole("switch", { name: "启用资源" }));
  await user.click(screen.getByRole("button", { name: "保存新修订" }));
  expect(screen.getByRole("alertdialog")).toHaveTextContent(
    "停用资源并保存配置",
  );
  await user.click(
    within(screen.getByRole("alertdialog")).getByRole("button", {
      name: "取消",
    }),
  );
  expect(screen.getByRole("switch", { name: "启用资源" })).not.toBeChecked();
  expect(requests.every((entry) => entry.method === "GET")).toBe(true);
});
it("Skill 历史进入全宽详情视图，按需加载并保留双修订阅读", async () => {
  const user = userEvent.setup();
  mount("skills");
  await screen.findByText("生产资源");
  expect(requests.some((entry) => entry.path.includes("version"))).toBe(false);
  expect(
    screen.queryByRole("button", { name: /测试/ }),
  ).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "版本历史" }));
  await user.click(
    await screen.findByRole("button", { name: "设 r2 为比较基线" }),
  );
  await user.click(screen.getByRole("button", { name: "查看修订 4" }));
  expect(
    await screen.findByRole("region", { name: "技能版本比较" }),
  ).toHaveTextContent("r2 → r4");
  await user.click(screen.getByRole("tab", { name: "基线 r2" }));
  expect(screen.getByText("固定正文 r2")).toBeVisible();
  await user.click(screen.getByRole("tab", { name: "目标 r4" }));
  expect(screen.getByText("固定正文 r4")).toBeVisible();
  const count = requests.length;
  await user.click(screen.getByRole("tab", { name: "概览" }));
  await user.click(screen.getByRole("tab", { name: "版本历史" }));
  expect(screen.getByText("固定正文 r4")).toBeVisible();
  expect(requests).toHaveLength(count);
});

it("在途资源创建确认离开后，旧完成不抢路由也不重读旧对象", async () => {
  delayWrite = true;
  const user = userEvent.setup();
  const { router } = mount("skills", "/skills/new");
  fireEvent.change(screen.getByLabelText("名称"), {
    target: { value: "新技能" },
  });
  await replaceCodeEditorText("Skill 正文（Markdown）", "正文");
  await user.click(screen.getByRole("button", { name: "新建技能" }));
  await waitFor(() => expect(delayed).toBeDefined());
  await user.click(screen.getByRole("link", { name: "返回" }));
  await user.click(screen.getByRole("button", { name: "放弃修改并离开" }));
  await screen.findByText("生产资源");
  await act(async () => delayed?.(Response.json(asset)));
  expect(router.state.location.pathname).toBe("/skills");
  expect(
    requests.some((entry) => entry.path === "/admin/platform/skills/asset"),
  ).toBe(false);
});
it("权限不足的编辑深链不读取正文", () => {
  identity.permissions = ["read"];
  mount("model-connections", "/model-connections/asset/edit");
  expect(screen.getByRole("status")).toHaveTextContent("无编辑此类资源的权限");
  expect(requests).toHaveLength(0);
});
it("身份变化卸载旧秘密；迟到保存不导航也不重读旧对象", async () => {
  delayWrite = true;
  const user = userEvent.setup();
  const { router } = mount(
    "model-connections",
    "/model-connections/asset/edit",
  );
  fireEvent.change(await screen.findByLabelText(/API key/), {
    target: { value: "identity-private-secret" },
  });
  await user.click(screen.getByRole("button", { name: "保存新修订" }));
  await waitFor(() => expect(delayed).toBeDefined());
  await act(async () => {
    identity.id = "next-user";
    identity.listeners.forEach((listener) => listener());
  });
  expect(await screen.findByLabelText(/API key/)).toHaveValue("");
  const reads = requests.filter((entry) => entry.method === "GET").length;
  await act(async () => delayed?.(Response.json(asset)));
  expect(router.state.location.pathname).toBe("/model-connections/asset/edit");
  expect(requests.filter((entry) => entry.method === "GET")).toHaveLength(
    reads,
  );
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
});

it("成功编辑回详情后仍返回原目录页，空密钥保留服务端秘密", async () => {
  const user = userEvent.setup();
  const { router } = mount(
    "model-connections",
    "/model-connections/asset?returnTo=%2Fmodel-connections%3Fpage%3D4",
  );
  await user.click(await screen.findByRole("link", { name: "编辑配置" }));
  fireEvent.change(await screen.findByLabelText("名称"), {
    target: { value: "更新资源名" },
  });
  await user.click(screen.getByRole("button", { name: "保存新修订" }));
  await waitFor(() =>
    expect(router.state.location.pathname).toBe("/model-connections/asset"),
  );
  expect(
    requests.find((entry) => entry.method === "PATCH")?.body,
  ).not.toHaveProperty("credential");
  await user.click(screen.getByRole("link", { name: "返回" }));
  await waitFor(() => expect(router.state.location.search).toBe("?page=4"));
});
it("自定义 MCP 详情只展示本次成功探测到的工具，失败或重新探测后清空", async () => {
  const user = userEvent.setup();
  mount("mcp-connections", "/mcp-connections/asset");
  const testButton = await screen.findByRole("button", { name: "测试连接" });
  expect(screen.queryByText("lookup")).not.toBeInTheDocument();
  expect(requests.every((r) => r.method === "GET")).toBe(true);
  await user.click(testButton);
  expect(await screen.findByRole("button", { name: /查看工具/ })).toBeVisible();
  expect(screen.queryByText("lookup")).not.toBeInTheDocument();
  delayWrite = true;
  await user.click(testButton);
  expect(
    screen.queryByRole("button", { name: /查看工具/ }),
  ).not.toBeInTheDocument();
  await act(async () =>
    delayed?.(
      Response.json(
        { error: { code: "MCP_CONNECTION_FAILED", message: "握手失败" } },
        { status: 502 },
      ),
    ),
  );
  expect(await screen.findByText("连接失败")).toBeVisible();
  expect(
    screen.queryByRole("button", { name: /查看工具/ }),
  ).not.toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent("MCP_CONNECTION_FAILED");
});

it.each(["model-connections", "mcp-connections"] as const)(
  "%s 测试抽屉只在显式开始时写入，错误局部保留",
  async (kind) => {
    const user = userEvent.setup();
    mount(kind, `/${kind}`, true);
    await screen.findByText("生产资源");
    expect(screen.getByRole("group", { name: "生产资源的操作" })).toBeVisible();
    await user.click(
      screen.getByRole("button", {
        name: kind === "model-connections" ? "测试连接" : "发现与测试",
      }),
    );
    const drawer = screen.getByRole("dialog");
    expect(requests.every((entry) => entry.method === "GET")).toBe(true);
    writeFailure = true;
    await user.click(within(drawer).getByRole("button", { name: "开始测试" }));
    expect(await within(drawer).findByRole("alert")).toHaveTextContent(
      "REVISION_CONFLICT",
    );
    expect(screen.getByRole("dialog")).toBeVisible();
    writeFailure = false;
    await user.click(within(drawer).getByRole("button", { name: "开始测试" }));
    if (kind === "model-connections") {
      expect(await within(drawer).findByText("模型调用成功")).toBeVisible();
      expect(within(drawer).getByText("耗时 32 ms")).toBeVisible();
      expect(
        requests
          .filter((r) => r.method === "POST")
          .every((r) => r.body?.model_id === "m1"),
      ).toBe(true);
    } else {
      expect(
        await within(drawer).findByText("服务端测试已返回。"),
      ).toBeVisible();
    }
    expect(
      requests
        .filter((entry) => entry.method === "POST")
        .map((entry) => entry.path),
    ).toEqual([
      `/admin/platform/${kind}/asset/test`,
      `/admin/platform/${kind}/asset/test`,
    ]);
  },
);
it("创建收到5xx明确提示结果未知，保留输入且不自动重发", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json(
        { error: { code: "GATEWAY_ERROR", message: "网关错误" } },
        { status: 502 },
      ),
    ),
  );
  const user = userEvent.setup();
  mount("skills", "/skills/new");
  fireEvent.change(screen.getByLabelText("名称"), {
    target: { value: "待核实技能" },
  });
  await replaceCodeEditorText("Skill 正文（Markdown）", "保留正文");
  await user.click(screen.getByRole("button", { name: "新建技能" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "本次写入结果尚未确认；重试前请先核对目录",
  );
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(readCodeEditorText("Skill 正文（Markdown）")).toBe("保留正文");
});

it("资源 Toggle 断连保留原状态，显式核验不重复写入", async () => {
  const user = userEvent.setup();
  mount("model-connections", "/model-connections/asset");
  await screen.findByRole("switch");
  vi.mocked(fetch).mockRejectedValueOnce(new TypeError("网络断开"));
  await user.click(screen.getByRole("switch", { hidden: true }));
  await user.click(screen.getByRole("button", { name: "确认停止" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "本次写入结果尚未确认",
  );
  expect(screen.getByRole("switch", { hidden: true })).toBeChecked();
  expect(screen.getByRole("switch", { hidden: true })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "取消" }));
  await user.click(screen.getByRole("button", { name: "核验资源状态" }));
  expect(
    vi.mocked(fetch).mock.calls.filter((call) => call[1]?.method === "PATCH"),
  ).toHaveLength(1);
});

it("资源 Toggle 错对象回执不误报完成，核验只重读", async () => {
  const user = userEvent.setup();
  mount("model-connections", "/model-connections/asset");
  await screen.findByRole("switch");
  vi.mocked(fetch).mockResolvedValueOnce(
    Response.json({ ...asset, id: "another-object" }),
  );
  await user.click(screen.getByRole("switch", { hidden: true }));
  await user.click(screen.getByRole("button", { name: "确认停止" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "本次写入结果尚未确认",
  );
  expect(screen.getByRole("switch", { hidden: true })).toBeChecked();
  await user.click(screen.getByRole("button", { name: "取消" }));
  await user.click(screen.getByRole("button", { name: "核验资源状态" }));
  expect(
    vi.mocked(fetch).mock.calls.filter((call) => call[1]?.method === "PATCH"),
  ).toHaveLength(1);
});

it("资源创建空 ID 回执提示核对目录，不误入已提交重读状态", async () => {
  const user = userEvent.setup();
  mount("skills", "/skills/new");
  fireEvent.change(screen.getByLabelText("名称"), {
    target: { value: "待核对技能" },
  });
  await replaceCodeEditorText("Skill 正文（Markdown）", "保留正文");
  vi.mocked(fetch).mockResolvedValueOnce(Response.json({ ...asset, id: "" }));
  await user.click(screen.getByRole("button", { name: "新建技能" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "本次写入结果尚未确认；重试前请先核对目录",
  );
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(screen.getByLabelText("名称")).toBeEnabled();
  expect(
    screen.queryByRole("button", { name: "重新读取已保存对象" }),
  ).not.toBeInTheDocument();
});

it("模型必填密钥基础同屏且自动定位，跨区保留同一秘密草稿", async () => {
  const user = userEvent.setup();
  mount("model-connections", "/model-connections/new");
  for (const [label, value] of [
    ["名称", "分区模型"],
    ["API Base URL", "https://model.example/v1"],
    ["模型 ID（逗号分隔）", "m1"],
  ])
    await user.type(screen.getByLabelText(label), value);
  await user.click(screen.getByRole("button", { name: "创建模型连接" }));
  await waitFor(() => expect(screen.getByLabelText("API key")).toHaveFocus());
  expect(screen.getByRole("tab", { name: "基础信息" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  const secret = screen.getByLabelText("API key");
  await user.type(secret, "section-key");
  await user.click(screen.getByRole("tab", { name: "模型能力" }));
  await user.click(screen.getByRole("tab", { name: "基础信息" }));
  expect(screen.getByLabelText("名称")).toHaveValue("分区模型");
  expect(screen.getByLabelText("API key")).toBe(secret);
  expect(secret).toHaveValue("section-key");
  expect(
    requests.every(
      (r) => r.method === "GET" && r.path.endsWith("/model-providers"),
    ),
  ).toBe(true);
});

it("Skill 预览中的空正文校验自动展开正文编辑，返回基础章节不丢预览选择", async () => {
  const user = userEvent.setup();
  mount("skills", "/skills/new");
  await user.type(screen.getByLabelText("名称"), "正文校验");
  await user.click(screen.getByRole("tab", { name: "正文与预览" }));
  await user.click(screen.getByRole("tab", { name: "预览" }));
  await user.click(screen.getByRole("tab", { name: "基础信息" }));
  await user.click(screen.getByRole("button", { name: "新建技能" }));
  await waitFor(() =>
    expect(screen.getByLabelText("Skill 正文（Markdown）")).toHaveFocus(),
  );
  expect(screen.getByRole("tab", { name: "正文与预览" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  await replaceCodeEditorText("Skill 正文（Markdown）", "# 尚未保存的正文");
  await user.click(screen.getByRole("tab", { name: "预览" }));
  await user.click(screen.getByRole("tab", { name: "基础信息" }));
  await user.click(screen.getByRole("tab", { name: "正文与预览" }));
  expect(screen.getByRole("tab", { name: "预览" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(screen.getByRole("heading", { name: "尚未保存的正文" })).toBeVisible();
  expect(requests).toHaveLength(0);
});

it("资源目录 Toggle 在途保持权威状态并同步防重，取消删除零写", async () => {
  delayWrite = true;
  const user = userEvent.setup();
  mount("model-connections");
  await screen.findByRole("button", { name: /^停止 / });
  await user.click(
    screen.getByRole("button", { name: "删除模型连接 生产资源" }),
  );
  await user.click(screen.getByRole("button", { name: "取消" }));
  expect(requests.every((entry) => entry.method === "GET")).toBe(true);
  await user.dblClick(
    screen.getByRole("button", { name: /^停止 /, hidden: true }),
  );
  await user.dblClick(screen.getByRole("button", { name: "确认停止" }));
  expect(requests.filter((entry) => entry.method === "PATCH")).toHaveLength(1);
  expect(
    screen.getByRole("button", { name: /^停止 /, hidden: true }),
  ).toHaveTextContent("停止");
  expect(
    screen.getByRole("button", { name: /^停止 /, hidden: true }),
  ).toHaveAttribute("aria-busy", "true");
  await act(async () => delayed?.(Response.json(asset)));
});

it("资源目录读取者的 Toggle 禁用，点击不写入", async () => {
  identity.permissions = ["read"];
  const user = userEvent.setup();
  mount("model-connections");
  const control = await screen.findByRole("button", { name: /^停止 / });
  expect(control).toBeDisabled();
  await user.click(control);
  expect(requests.every((entry) => entry.method === "GET")).toBe(true);
});

it.each(["model-connections", "mcp-connections", "skills"] as const)(
  "%s 名称可进详情，删除确认携带所见CAS并在末页删除后收页",
  async (kind) => {
    let deleted = false;
    const deletionWrites: { path: string; body: unknown }[] = [];
    const reads: URL[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: string, options?: RequestInit) => {
        const url = new URL(input, "http://localhost");
        if (options?.method === "DELETE") {
          deletionWrites.push({
            path: url.pathname,
            body: JSON.parse(String(options.body)),
          });
          deleted = true;
          return Response.json({
            ...asset,
            enabled: false,
            deleted_at: "2026-10-27T11:00:00Z",
          });
        }
        reads.push(url);
        return Response.json({
          items: deleted ? [] : [asset],
          total: deleted ? 50 : 51,
        });
      }),
    );
    const user = userEvent.setup();
    const { router } = mount(kind, `/${kind}?page=3`);
    const name = await screen.findByRole("link", { name: "生产资源" });
    expect(name).toHaveAttribute(
      "href",
      expect.stringContaining(`/${kind}/asset`),
    );
    const remove = screen.getByRole("button", { name: /^删除.*生产资源$/ });
    expect(remove).not.toHaveClass("ui-button--danger");
    await user.click(remove);
    expect(deletionWrites).toHaveLength(0);
    await user.type(screen.getByLabelText("删除原因"), "已核实不再使用");
    await user.click(screen.getByRole("button", { name: "确认删除" }));
    await waitFor(() =>
      expect(
        new URLSearchParams(router.state.location.search).get("page"),
      ).toBe("2"),
    );
    expect(deletionWrites).toEqual([
      {
        path: `/admin/platform/${kind}/asset`,
        body: { expected_revision: 4, reason: "已核实不再使用" },
      },
    ]);
    await waitFor(() =>
      expect(reads.at(-1)?.searchParams.get("offset")).toBe("25"),
    );
  },
);

it("已删资源的编辑深链保留公开配置和历史阅读，禁止再编辑或启用", async () => {
  const original = fetch;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      if (String(input).endsWith("/skills/asset"))
        return Response.json({
          ...asset,
          enabled: false,
          deleted_at: "2026-10-27T11:00:00Z",
        });
      return original(input, options);
    }),
  );
  const user = userEvent.setup();
  mount("skills", "/skills/asset/edit");
  await screen.findByRole("heading", { name: "生产资源" });
  expect(screen.getByText("已删除")).toBeVisible();
  expect(screen.queryByLabelText("名称")).not.toBeInTheDocument();
  expect(
    screen.queryByRole("link", { name: "编辑配置" }),
  ).not.toBeInTheDocument();
  expect(screen.getByRole("switch")).toBeDisabled();
  await user.click(screen.getByRole("tab", { name: "版本历史" }));
  await screen.findByRole("button", { name: "查看修订 4" });
  expect(requests.every((entry) => entry.method === "GET")).toBe(true);
});

it("厂商入口预填端点与协议，仅显式展开后访问 OpenRouter 官方模型目录，保存所选模型", async () => {
  const user = userEvent.setup();
  mount("model-connections");
  expect(await screen.findByText("生产资源")).toBeVisible();
  await user.click(
    await screen.findByRole("link", { name: "配置 OpenRouter，未创建连接" }),
  );
  const url = await screen.findByLabelText("API Base URL");
  expect(url).toHaveValue(openRouterPreset.base_url);
  expect(screen.getByLabelText("API 协议")).toHaveTextContent("OpenAI 兼容");
  expect(screen.getByLabelText("模型 ID（逗号分隔）")).toHaveValue("");
  expect(requests.some((r) => r.path.endsWith("/openrouter/models"))).toBe(
    false,
  );
  await user.click(screen.getByRole("button", { name: "从官方目录选择模型" }));
  const list = await screen.findByLabelText("OpenRouter 模型");
  await user.type(screen.getByLabelText("搜索官方模型"), "generic");
  await user.click(list);
  await user.click(
    await screen.findByRole("option", {
      name: "Generic Chat · vendor/generic",
    }),
  );
  await user.click(screen.getByRole("button", { name: "添加到连接" }));
  expect(screen.getByLabelText("模型 ID（逗号分隔）")).toHaveValue(
    "vendor/generic",
  );
  await user.type(screen.getByLabelText("名称"), "路由模型");
  await user.type(screen.getByLabelText("API key"), "synthetic-provider-key");
  await user.click(screen.getByRole("button", { name: "创建模型连接" }));
  await waitFor(() =>
    expect(requests.find((r) => r.method === "POST")?.body).toMatchObject({
      preset_id: "openrouter",
      provider: "openai-compatible",
      base_url: openRouterPreset.base_url,
      model_ids: ["vendor/generic"],
    }),
  );
});
