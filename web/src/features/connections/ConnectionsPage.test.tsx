/** 连接任务真实表单与数据路由交互；请求为合成替身，不代表外部连接验收。 */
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
import { ConnectionsPage } from "./ConnectionsPage";
import {
  ConnectionCreatePage,
  ConnectionDetailPage,
  ConnectionEditPage,
  DorisGrantsPage,
} from "./ConnectionPages";
import { ToastProvider } from "../../components/Toast";
import { ConnectionDefaults } from "./types";
const identity = vi.hoisted(() => ({
  permissions: ["read", "connections.manage"],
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
const connection = {
  id: "source",
  name: "生产数据",
  kind: "doris",
  revision: 2,
  credential_generation: 3,
  credential_revisions: [2],
  enabled: true,
  config: {
    ...ConnectionDefaults.config,
    host: "source.example",
    database: "tenant_db",
    extension: { retained: true },
  },
};
let writeFailure = false;
let readFailure = false;
let created = false;
let delayed: ((value: Response) => void) | undefined;
let delayWrite = false;
let requests: {
  path: string;
  method: string;
  body?: Record<string, unknown>;
}[] = [];
beforeEach(() => {
  identity.permissions = ["read", "connections.manage"];
  identity.id = "u";
  requests = [];
  writeFailure = false;
  readFailure = false;
  created = false;
  delayWrite = false;
  delayed = undefined;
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
      if (method !== "GET") {
        if (delayWrite)
          return new Promise<Response>((resolve) => {
            delayed = resolve;
          });
        if (writeFailure)
          return Response.json(
            { error: { code: "REVISION_CONFLICT", message: "修订冲突" } },
            { status: 409 },
          );
        created = true;
        return Response.json(connection);
      }
      if (url.pathname.endsWith("/doris-grants"))
        throw new Error("禁止编造授权 GET");
      if (url.pathname.endsWith("/connections"))
        return Response.json({ items: [connection], total: 125 });
      if (url.pathname.endsWith("/revisions"))
        return Response.json({ items: [], total: 0 });
      if (created && readFailure)
        return Response.json(
          { error: { code: "READ_FAILED", message: "读取故障" } },
          { status: 503 },
        );
      return Response.json(connection);
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
function mount(path: string | string[], strict = false) {
  const router = createMemoryRouter(
    [
      { path: "/connections", element: <ConnectionsPage /> },
      { path: "/connections/new", element: <ConnectionCreatePage /> },
      { path: "/connections/:id/edit", element: <ConnectionEditPage /> },
      { path: "/connections/:id/doris-grants", element: <DorisGrantsPage /> },
      { path: "/connections/:id", element: <ConnectionDetailPage /> },
    ],
    { initialEntries: typeof path === "string" ? [path] : path },
  );
  render(
    strict ? (
      <StrictMode>
        <ToastProvider>
          <RouterProvider router={router} />
        </ToastProvider>
      </StrictMode>
    ) : (
      <ToastProvider>
        <RouterProvider router={router} />
      </ToastProvider>
    ),
  );
  return router;
}
it.each(["/connections", "/connections/source"])(
  "%s 软删除原因在POP离页前保护，取消保稿且复用单一Guard",
  async (path) => {
    const user = userEvent.setup();
    const router = mount(["/connections/new", path]);
    await user.click(
      await screen.findByRole("button", { name: "删除连接 生产数据" }),
    );
    await user.type(screen.getByLabelText("删除原因"), "尚未提交的删除原因");
    await act(() => router.navigate(-1));
    await screen.findByRole("alertdialog", {
      name: "离开前放弃未保存的修改？",
    });
    expect(router.state.blockers.size).toBe(1);
    await user.click(screen.getByRole("button", { name: "继续编辑" }));
    expect(screen.getByLabelText("删除原因")).toHaveValue("尚未提交的删除原因");
    await act(() => router.navigate(-1));
    await user.click(screen.getByRole("button", { name: "放弃修改并离开" }));
    await waitFor(() =>
      expect(router.state.location.pathname).toBe("/connections/new"),
    );
    expect(router.state.historyAction).toBe("POP");
    expect(requests.every((entry) => entry.method === "GET")).toBe(true);
  },
);
it("目录无常驻表单，新建取消零写并恢复页码和软删除筛选", async () => {
  const user = userEvent.setup();
  const router = mount("/connections?page=3&include_deleted=true");
  await screen.findByText("生产数据");
  expect(screen.queryByLabelText("名称")).not.toBeInTheDocument();
  await user.click(screen.getByRole("link", { name: "新建数据库连接" }));
  expect(screen.getByLabelText("名称")).toHaveValue("");
  await user.click(screen.getByRole("link", { name: "取消" }));
  await screen.findByText("生产数据");
  expect(router.state.location.search).toBe("?page=3&include_deleted=true");
  expect(
    screen.getByRole("checkbox", { name: "显示已删除连接" }),
  ).toBeChecked();
  const before = requests.length;
  await user.click(screen.getByRole("checkbox", { name: "显示已删除连接" }));
  await waitFor(() => expect(requests.length).toBeGreaterThan(before));
  expect(requests.slice(before)).toEqual([
    {
      path: "/admin/platform/connections?offset=0&limit=25&include_deleted=false&category=database",
      method: "GET",
      body: undefined,
    },
  ]);
  expect(requests.every((entry) => entry.method === "GET")).toBe(true);
});

it("轮换的本地关闭与唯一离页保护协作，继续编辑保留秘密，关闭后解除保护", async () => {
  const user = userEvent.setup();
  const router = mount("/connections/source");
  await user.click(await screen.findByRole("button", { name: "更多操作" }));
  await user.click(screen.getByRole("menuitem", { name: "轮换凭据" }));
  await user.type(screen.getByLabelText("用户名"), "local-user");
  await user.type(screen.getByLabelText("密码"), "local-secret");
  await user.click(screen.getByRole("button", { name: "关闭弹窗" }));
  expect(screen.getAllByRole("alertdialog")).toHaveLength(1);
  await user.click(screen.getByRole("button", { name: "继续编辑" }));
  await act(async () => router.navigate("/connections?page=5"));
  expect(screen.getAllByRole("alertdialog")).toHaveLength(1);
  await user.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(router.state.location.pathname).toBe("/connections/source");
  expect(screen.getByLabelText("密码")).toHaveValue("local-secret");
  await user.click(screen.getByRole("button", { name: "关闭弹窗" }));
  await user.click(screen.getByRole("button", { name: "放弃修改并关闭" }));
  await act(async () => router.navigate("/connections?page=5"));
  await waitFor(() => expect(router.state.location.search).toBe("?page=5"));
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  expect(requests.every((entry) => entry.method === "GET")).toBe(true);
});

it("StrictMode 列表直接测试并以Toast反馈，同步防重，指标仅按需 GET", async () => {
  const user = userEvent.setup();
  mount("/connections", true);
  await screen.findByText("生产数据");
  expect(requests.every((entry) => entry.method === "GET")).toBe(true);
  delayWrite = true;
  await user.dblClick(screen.getByRole("button", { name: "测试连接" }));
  expect(requests.filter((entry) => entry.method === "POST")).toHaveLength(1);
  await act(async () =>
    delayed?.(Response.json({ status: "PASSED", elapsed_ms: 12 })),
  );
  expect(await screen.findByText("生产数据：连接测试成功")).toBeVisible();
  expect(
    screen.queryByRole("button", { name: "开始测试" }),
  ).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "池指标" }));
  await waitFor(() =>
    expect(
      requests.some(
        (entry) =>
          entry.path === "/admin/platform/connections/source/metrics",
      ),
    ).toBe(true),
  );
  expect(
    requests
      .filter((entry) => entry.path.endsWith("/metrics"))
      .every((entry) => entry.method === "GET"),
  ).toBe(true);
});
it("对象详情深链默认只读；编辑的未应用 JSON 参与离页保护并保留未知字段", async () => {
  const user = userEvent.setup();
  const router = mount(
    "/connections/source?returnTo=%2Fconnections%3Fpage%3D3%26include_deleted%3Dtrue",
  );
  await screen.findByRole("heading", { name: "生产数据" });
  expect(screen.queryByLabelText("主机")).not.toBeInTheDocument();
  await user.click(screen.getByRole("link", { name: "编辑配置" }));
  expect(await screen.findByLabelText("主机")).toHaveValue("source.example");
  await user.click(screen.getByRole("tab", { name: "原始配置" }));
  fireEvent.change(screen.getByLabelText("连接配置 JSON"), {
    target: {
      value:
        '{"extension": {"retained": true}, "host": "new.example", "database": "tenant_db"}',
    },
  });
  await user.click(screen.getByRole("link", { name: "取消" }));
  await user.click(
    within(screen.getByRole("alertdialog")).getByRole("button", {
      name: "继续编辑",
    }),
  );
  expect(screen.getByLabelText("连接配置 JSON")).toHaveValue(
    '{"extension": {"retained": true}, "host": "new.example", "database": "tenant_db"}',
  );
  await user.click(screen.getByRole("button", { name: "应用本地配置" }));
  await user.click(screen.getByRole("button", { name: "保存新修订" }));
  await waitFor(() =>
    expect(router.state.location.pathname).toBe("/connections/source"),
  );
  const write = requests.find((entry) => entry.method === "POST");
  expect(write?.path).toBe("/admin/platform/connections/source/revisions");
  expect(write?.body).toEqual({
    expected_revision: 2,
    config: {
      extension: { retained: true },
      host: "new.example",
      database: "tenant_db",
    },
  });
  await user.click(screen.getByRole("link", { name: "返回" }));
  await waitFor(() =>
    expect(router.state.location.search).toBe("?page=3&include_deleted=true"),
  );
});
it("编辑 CAS 失败保留输入且不离开", async () => {
  writeFailure = true;
  const user = userEvent.setup();
  const router = mount("/connections/source/edit");
  fireEvent.change(await screen.findByLabelText("主机"), {
    target: { value: "my-draft.example" },
  });
  await user.click(screen.getByRole("button", { name: "保存新修订" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "REVISION_CONFLICT",
  );
  expect(screen.getByLabelText("主机")).toHaveValue("my-draft.example");
  expect(router.state.location.pathname).toBe("/connections/source/edit");
});
it("已有连接只改凭据也触发离页保护，取消离开保留秘密且不写入", async () => {
  const user = userEvent.setup();
  const router = mount("/connections/source/edit");
  await screen.findByLabelText("密码");
  fireEvent.change(screen.getByLabelText("用户名"), {
    target: { value: "changed-user" },
  });
  fireEvent.change(screen.getByLabelText("密码"), {
    target: { value: "changed-secret" },
  });
  await user.click(screen.getByRole("link", { name: "取消" }));
  await screen.findByRole("alertdialog", { name: "离开前放弃未保存的修改？" });
  await user.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(router.state.location.pathname).toBe("/connections/source/edit");
  expect(screen.getByLabelText("用户名")).toHaveValue("changed-user");
  expect(screen.getByLabelText("密码")).toHaveValue("changed-secret");
  expect(requests.every((entry) => entry.method === "GET")).toBe(true);
});
it("创建成功读取失败后清秘密，只重读一次写入并定位真实对象", async () => {
  readFailure = true;
  const user = userEvent.setup();
  const router = mount("/connections/new?returnTo=%2Fconnections%3Fpage%3D2");
  fireEvent.change(screen.getByLabelText("名称"), {
    target: { value: "新连接" },
  });
  fireEvent.change(screen.getByLabelText("主机"), {
    target: { value: "source.example" },
  });
  fireEvent.change(screen.getByLabelText("数据库"), {
    target: { value: "tenant_db" },
  });
  fireEvent.change(screen.getByLabelText("密码"), {
    target: { value: "temporary-secret" },
  });
  await user.click(screen.getByRole("button", { name: "登记连接" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "操作已提交，但状态刷新失败",
  );
  expect(screen.getByLabelText("密码")).toHaveValue("");
  expect(screen.getByLabelText("名称")).toBeDisabled();
  readFailure = false;
  await user.click(screen.getByRole("button", { name: "重新读取已登记连接" }));
  await waitFor(() =>
    expect(router.state.location.pathname).toBe("/connections/source"),
  );
  expect(requests.filter((entry) => entry.method !== "GET")).toHaveLength(1);
  await user.click(screen.getByRole("link", { name: "返回" }));
  await waitFor(() => expect(router.state.location.search).toBe("?page=2"));
});
it("在途创建离开后，迟到成功不读取旧对象也不抢回路由", async () => {
  delayWrite = true;
  const user = userEvent.setup();
  const router = mount("/connections/new");
  for (const [label, value] of [
    ["名称", "延迟连接"],
    ["主机", "source.example"],
    ["数据库", "tenant_db"],
  ])
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  await user.click(screen.getByRole("button", { name: "登记连接" }));
  await waitFor(() => expect(delayed).toBeDefined());
  await user.click(screen.getByRole("link", { name: "取消" }));
  await user.click(screen.getByRole("button", { name: "放弃修改并离开" }));
  await screen.findByText("生产数据");
  await act(async () => delayed?.(Response.json(connection)));
  expect(router.state.location.pathname).toBe("/connections");
  expect(
    requests.some(
      (entry) =>
        entry.path === "/admin/platform/connections/source" &&
        entry.method === "GET",
    ),
  ).toBe(false);
});
it("旧 Doris 授权深链仅显示兼容说明，无授权读取或写入", async () => {
  const user = userEvent.setup();
  const router = mount("/connections/source/doris-grants");
  expect(
    await screen.findByRole("heading", { name: "旧协议兼容说明" }),
  ).toBeVisible();
  expect(screen.getByText(/服务端没有授权读取接口/)).toBeVisible();
  expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  await user.click(screen.getByRole("link", { name: "返回连接详情" }));
  await waitFor(() =>
    expect(router.state.location.pathname).toBe("/connections/source"),
  );
  expect(
    requests.every(
      (entry) =>
        entry.method === "GET" && !entry.path.endsWith("/doris-grants"),
    ),
  ).toBe(true);
});

it("没有管理权限的编辑深链显示状态且不读取配置正文", () => {
  identity.permissions = ["read"];
  mount("/connections/source/edit");
  expect(screen.getByRole("status")).toHaveTextContent("无管理数据连接的权限");
  expect(requests).toHaveLength(0);
});

it("权限收回立即卸载连接秘密，迟到写入不能刷新或导航", async () => {
  delayWrite = true;
  const user = userEvent.setup();
  const router = mount("/connections/new");
  for (const [label, value] of [
    ["名称", "旧身份连接"],
    ["主机", "source.example"],
    ["数据库", "tenant_db"],
    ["密码", "old-secret"],
  ])
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  await user.click(screen.getByRole("button", { name: "登记连接" }));
  await waitFor(() => expect(delayed).toBeDefined());
  await act(async () => {
    identity.permissions = ["read"];
    identity.listeners.forEach((listener) => listener());
  });
  expect(screen.getByRole("status")).toHaveTextContent("无管理数据连接的权限");
  expect(screen.queryByLabelText("密码")).not.toBeInTheDocument();
  await act(async () => delayed?.(Response.json(connection)));
  expect(router.state.location.pathname).toBe("/connections/new");
  expect(requests.filter((entry) => entry.method === "GET")).toHaveLength(0);
});

it("配置 JSON 字段类型错误明确反馈，不能绕过 dirty 或发送旧配置", async () => {
  const user = userEvent.setup();
  mount("/connections/source/edit");
  await screen.findByLabelText("主机");
  await user.click(screen.getByRole("tab", { name: "原始配置" }));
  fireEvent.change(screen.getByLabelText("连接配置 JSON"), {
    target: { value: '{"port":"bad"}' },
  });
  await user.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(screen.getByRole("alert")).toHaveTextContent("连接配置字段类型不正确");
  expect(screen.getByRole("button", { name: "保存新修订" })).toBeDisabled();
  fireEvent.change(screen.getByLabelText("主机"), {
    target: { value: "new-draft.example" },
  });
  expect(screen.getByLabelText("连接配置 JSON")).toHaveValue('{"port":"bad"}');
  expect(screen.getByRole("button", { name: "保存新修订" })).toBeDisabled();
  await user.click(screen.getByRole("link", { name: "取消" }));
  expect(screen.getByRole("alertdialog")).toHaveTextContent(
    "离开前放弃未保存的修改",
  );
  expect(requests.every((entry) => entry.method === "GET")).toBe(true);
});
it("连接详情不再引导配置旧授权矩阵，账号说明明确默认数据库可空", async () => {
  mount("/connections/source");
  expect(await screen.findByText(/默认数据库可空/)).toBeVisible();
  expect(
    screen.queryByRole("link", { name: "Doris 数据授权" }),
  ).not.toBeInTheDocument();
  expect(requests.every((entry) => !entry.path.endsWith("/doris-grants"))).toBe(
    true,
  );
});

it("创建断连结果未知，明确提示先核对目录且不自动重发", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => {
      throw new TypeError("网络断开");
    }),
  );
  const user = userEvent.setup();
  mount("/connections/new");
  for (const [label, value] of [
    ["名称", "待核实连接"],
    ["主机", "source.example"],
    ["数据库", "tenant_db"],
  ])
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  await user.click(screen.getByRole("button", { name: "登记连接" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "本次写入结果尚未确认；重试前请先核对目录",
  );
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(screen.getByLabelText("名称")).toHaveValue("待核实连接");
});

it("连接 Toggle 错对象回执保持原状态，核验不会再次 PATCH", async () => {
  const user = userEvent.setup();
  mount("/connections/source");
  await screen.findByRole("switch");
  vi.mocked(fetch).mockResolvedValueOnce(
    Response.json({ ...connection, id: "another-object" }),
  );
  await user.click(screen.getByRole("switch", { hidden: true }));
  await user.click(screen.getByRole("button", { name: "确认停止" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "本次写入结果尚未确认",
  );
  expect(screen.getByRole("switch", { hidden: true })).toBeChecked();
  await user.click(screen.getByRole("button", { name: "取消" }));
  await user.click(screen.getByRole("button", { name: "核验连接状态" }));
  expect(
    vi.mocked(fetch).mock.calls.filter((call) => call[1]?.method === "PATCH"),
  ).toHaveLength(1);
});

it.each(["删除连接", "轮换凭据"] as const)(
  "%s 收到其它对象回执时保留会话并提示结果未知，不重读或宣告完成",
  async (operation) => {
    const user = userEvent.setup();
    mount("/connections/source");
    if (operation === "删除连接")
      await user.click(
        await screen.findByRole("button", { name: "删除连接 生产数据" }),
      );
    else {
      await user.click(await screen.findByRole("button", { name: "更多操作" }));
      await user.click(screen.getByRole("menuitem", { name: operation }));
    }
    if (operation === "删除连接")
      await user.type(screen.getByLabelText("删除原因"), "已核实不再使用");
    if (operation === "轮换凭据") {
      await user.type(screen.getByLabelText("密码"), "local-secret");
      await user.click(screen.getByRole("button", { name: "验证并轮换凭据" }));
    }
    const before = requests.length;
    vi.mocked(fetch).mockResolvedValueOnce(
      Response.json({ ...connection, id: "another-object" }),
    );
    await user.click(
      within(screen.getByRole("alertdialog")).getByRole("button", {
        name: operation === "轮换凭据" ? "验证并轮换凭据" : "确认删除",
      }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      operation === "删除连接"
        ? "删除结果尚未确认"
        : "本次写入结果尚未确认；重试前请先核对目录",
    );
    expect(screen.getByRole("alertdialog")).toBeVisible();
    expect(
      requests.slice(before).filter((entry) => entry.method === "GET"),
    ).toHaveLength(0);
    expect(
      vi.mocked(fetch).mock.calls.filter((call) => call[1]?.method !== "GET"),
    ).toHaveLength(1);
  },
);

it("创建空 ID 回执属于结果未知，不进入已提交重读或自动再创建", async () => {
  const user = userEvent.setup();
  mount("/connections/new");
  for (const [label, value] of [
    ["名称", "待核对连接"],
    ["主机", "source.example"],
    ["数据库", "tenant_db"],
  ])
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  vi.mocked(fetch).mockResolvedValueOnce(
    Response.json({ ...connection, id: "" }),
  );
  await user.click(screen.getByRole("button", { name: "登记连接" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "本次写入结果尚未确认；重试前请先核对目录",
  );
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(screen.getByLabelText("名称")).toBeEnabled();
  expect(
    screen.queryByRole("button", { name: "重新读取已登记连接" }),
  ).not.toBeInTheDocument();
});

it("连接章节保留秘密和未应用 JSON，隐藏必填错误切回地址并聚焦", async () => {
  const user = userEvent.setup();
  mount("/connections/new");
  await user.type(screen.getByLabelText("名称"), "分区草稿");
  expect(screen.getByLabelText("数据库")).not.toBeRequired();
  const secret = screen.getByLabelText("密码");
  await user.type(secret, "section-secret");
  await user.click(screen.getByRole("tab", { name: "高级参数" }));
  await user.click(screen.getByRole("button", { name: "登记连接" }));
  await waitFor(() => expect(screen.getByLabelText("主机")).toHaveFocus());
  expect(screen.getByRole("tab", { name: "基础信息" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(requests).toHaveLength(0);
  await user.click(screen.getByRole("tab", { name: "原始配置" }));
  const json = screen.getByLabelText("连接配置 JSON");
  fireEvent.change(json, { target: { value: '{"host":unfinished' } });
  await user.click(screen.getByRole("tab", { name: "基础信息" }));
  expect(screen.getByLabelText("密码")).toBe(secret);
  expect(secret).toHaveValue("section-secret");
  await user.click(screen.getByRole("tab", { name: "原始配置" }));
  expect(screen.getByLabelText("连接配置 JSON")).toBe(json);
  expect(json).toHaveValue('{"host":unfinished');
  expect(screen.getByRole("button", { name: "登记连接" })).toBeDisabled();
});

it("空默认数据库可登记，新账号不触发授权矩阵请求", async () => {
  const user = userEvent.setup();
  const router = mount("/connections/new");
  await user.type(screen.getByLabelText("名称"), "无默认库");
  await user.type(screen.getByLabelText("主机"), "source.example");
  await user.click(screen.getByRole("button", { name: "登记连接" }));
  await waitFor(() =>
    expect(router.state.location.pathname).toBe("/connections/source"),
  );
  expect(requests.find((entry) => entry.method === "POST")?.body).toMatchObject(
    { config: { database: "", port: 9030 } },
  );
  expect(requests.every((entry) => !entry.path.includes("doris-grants"))).toBe(
    true,
  );
});

it("轮换查看公开修订使用独立阅读弹窗，返回不丢秘密和兼容选择", async () => {
  const user = userEvent.setup();
  vi.mocked(fetch)
    .mockResolvedValueOnce(Response.json(connection))
    .mockResolvedValueOnce(
      Response.json({
        items: [{ ...connection, credential_verified: true }],
        total: 1,
      }),
    );
  mount("/connections/source");
  await user.click(await screen.findByRole("button", { name: "更多操作" }));
  await user.click(screen.getByRole("menuitem", { name: "轮换凭据" }));
  await user.type(screen.getByLabelText("密码"), "local-secret");
  await user.click(
    await screen.findByRole("button", { name: "查看 r2 公开配置" }),
  );
  const reader = screen.getByRole("dialog", { name: "r2 · 公开连接配置" });
  expect(within(reader).queryByLabelText("密码")).not.toBeInTheDocument();
  await user.click(within(reader).getByRole("button", { name: "关闭弹窗" }));
  expect(screen.getByLabelText("密码")).toHaveValue("local-secret");
  expect(screen.getByRole("checkbox", { name: /轮换验证 r2/ })).toBeChecked();
  expect(screen.getByRole("checkbox", { name: /轮换验证 r2/ })).toBeDisabled();
  expect(requests.every((entry) => entry.method === "GET")).toBe(true);
});
