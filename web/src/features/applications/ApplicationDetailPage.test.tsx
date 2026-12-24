/** 一次性应用secret跨权威重读仍可保存，关闭后不再显示；使用合成HTTP响应。 */
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, screen, within } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { applicationBudgetDefaults } from "../../api/generated/applicationDefaults";
import type { Application } from "./contracts";
import { ApplicationDetailPage } from "./ApplicationDetailPage";
import { resetSession } from "../auth/session";
const auth = {
  can: (permission: string) =>
    ["applications.read", "applications.manage"].includes(permission),
  user: {
    id: "u",
    tenant_id: "t",
    permissions: ["applications.read", "applications.manage"],
    is_admin: true,
    mfa_enabled: true,
  },
};
vi.mock("../auth/AuthProvider", () => ({ useAuth: () => auth }));
afterEach(() => {
  cleanup();
  resetSession();
  vi.unstubAllGlobals();
});
const timestamp = "2026-10-29T00:00:00Z";
const credential = {
  id: "credential-a",
  name: "test-key",
  fingerprint: "test-fingerprint",
  enabled: true,
  created_at: timestamp,
  expires_at: null,
  revoked_at: null,
  last_used_at: null,
};
function application(): Application {
  return {
    id: "app-a",
    name: "测试应用",
    description: "隔离测试",
    owner_id: "u",
    owner_name: "owner",
    enabled: true,
    service_identity_id: "service-a",
    revision: 1,
    authz_revision: 1,
    scopes: [],
    grants: [],
    budgets: { ...applicationBudgetDefaults },
    credentials: [],
    credential_total: 0,
    created_at: timestamp,
    last_used_at: null,
  };
}
it("签发secret只显示一次，重读改修订不丢失一次展示，关闭不重复签发", async () => {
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
  const app = application();
  let issues = 0;
  const bodies: unknown[] = [];
  const paths: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      paths.push(input);
      if (input.endsWith("/csrf")) return Response.json({ csrf_token: "csrf" });
      if (input.endsWith("/credentials") && options?.method === "POST") {
        issues += 1;
        bodies.push(JSON.parse(String(options.body)));
        app.revision = 2;
        app.credentials = [credential];
        app.credential_total = 1;
        return Response.json(
          {
            credential,
            client_id: "app-a",
            client_secret: "synthetic-once-secret",
            expires_at: credential.expires_at,
          },
          { status: 201 },
        );
      }
      if (input.endsWith("/credentials?limit=25&offset=0"))
        return Response.json({
          items: app.credentials,
          total: app.credential_total,
        });
      return Response.json(app);
    }),
  );
  const router = createMemoryRouter(
    [{ path: "/system/applications/:id", element: <ApplicationDetailPage /> }],
    { initialEntries: ["/system/applications/app-a"] },
  );
  render(<RouterProvider router={router} />);
  const user = userEvent.setup();
  await screen.findByRole("heading", { name: "测试应用" });
  expect(paths.some((path) => path.includes("policy-options"))).toBe(false);
  expect(
    screen.queryByRole("tab", { name: "接口与资源" }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole("tab", { name: "调用预算" }),
  ).not.toBeInTheDocument();
  expect(screen.queryByLabelText("有效期（秒）")).not.toBeInTheDocument();
  await user.type(screen.getByLabelText("凭证名称"), "test-key");
  const form = screen.getByRole("button", { name: "颁发凭证" }).closest("form");
  if (!form) throw new Error("缺少凭据表单");
  await user.click(within(form).getByRole("button", { name: "颁发凭证" }));
  const dialog = await screen.findByRole("dialog", {
    name: "应用凭证（仅显示一次）",
  });
  expect(dialog).toHaveTextContent("synthetic-once-secret");
  await vi.waitFor(() =>
    expect(
      paths.filter((path) => path.endsWith("/applications/app-a")),
    ).toHaveLength(2),
  );
  expect(dialog).toHaveTextContent("synthetic-once-secret");
  await user.click(
    within(dialog).getByRole("button", { name: "已安全保存，关闭" }),
  );
  expect(screen.queryByText(/synthetic-once-secret/)).not.toBeInTheDocument();
  expect(paths.some((path) => path.endsWith("/reauthenticate"))).toBe(false);
  expect(issues).toBe(1);
  expect(bodies).toEqual([
    { name: "test-key", operation_id: expect.any(String) },
  ]);
  expect(screen.queryByText(/client_secret:/)).not.toBeInTheDocument();
});

it("禁用凭证经站内确认后只提交一次，重读后不再可用", async () => {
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
  const app = application();
  app.credentials = [{ ...credential }];
  app.credential_total = 1;
  let disables = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      if (input.endsWith("/csrf")) return Response.json({ csrf_token: "csrf" });
      if (options?.method === "DELETE") {
        disables += 1;
        app.credentials = [
          { ...credential, enabled: false, revoked_at: timestamp },
        ];
        app.revision = 2;
        return new Response(null, { status: 204 });
      }
      if (input.includes("/credentials?"))
        return Response.json({
          items: app.credentials,
          total: app.credential_total,
        });
      return Response.json(app);
    }),
  );
  const router = createMemoryRouter(
    [{ path: "/system/applications/:id", element: <ApplicationDetailPage /> }],
    { initialEntries: ["/system/applications/app-a"] },
  );
  render(<RouterProvider router={router} />);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "禁用凭证" }));
  const dialog = await screen.findByRole("alertdialog", {
    name: "禁用应用凭证",
  });
  expect(disables).toBe(0);
  expect(within(dialog).queryByLabelText("当前密码")).not.toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: "确认禁用" }));
  expect(
    await screen.findByRole("cell", { name: "已禁用" }),
  ).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "禁用凭证" })).toBeDisabled();
  expect(disables).toBe(1);
});

it("禁用响应未知后关闭重开，只GET核验且不会再次发送DELETE", async () => {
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
  const app = application();
  app.credentials = [{ ...credential }];
  app.credential_total = 1;
  let disables = 0;
  let reads = 0;
  let reauthentications = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      if (input.endsWith("/csrf")) return Response.json({ csrf_token: "csrf" });
      if (input.endsWith("/reauthenticate")) {
        reauthentications += 1;
        return Response.json({
          authenticated_at: timestamp,
          auth_methods: ["password"],
        });
      }
      if (options?.method === "DELETE") {
        disables += 1;
        throw new TypeError("synthetic-response-lost");
      }
      if (input.includes("/credentials?"))
        return Response.json({
          items: app.credentials,
          total: app.credential_total,
        });
      reads += 1;
      return Response.json(app);
    }),
  );
  const router = createMemoryRouter(
    [{ path: "/system/applications/:id", element: <ApplicationDetailPage /> }],
    { initialEntries: ["/system/applications/app-a"] },
  );
  render(<RouterProvider router={router} />);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "禁用凭证" }));
  let dialog = await screen.findByRole("alertdialog", { name: "禁用应用凭证" });
  await user.click(within(dialog).getByRole("button", { name: "确认禁用" }));
  expect(
    await within(dialog).findByRole("button", { name: "核验凭证状态" }),
  ).toBeEnabled();
  await user.click(within(dialog).getByRole("button", { name: "取消" }));
  await user.click(screen.getByRole("button", { name: "禁用凭证" }));
  dialog = await screen.findByRole("alertdialog", { name: "禁用应用凭证" });
  await user.click(
    within(dialog).getByRole("button", { name: "核验凭证状态" }),
  );
  expect(reads).toBe(2);
  expect(disables).toBe(1);
  expect(reauthentications).toBe(0);
});

it("凭证清空只处理本地名称，不重读或丢失应用信息草稿", async () => {
  const app = application();
  let reads = 0;
  let writes = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      if (options?.method && options.method !== "GET") writes += 1;
      if (input.includes("/credentials?"))
        return Response.json({ items: [], total: 0 });
      reads += 1;
      return Response.json(app);
    }),
  );
  const router = createMemoryRouter(
    [{ path: "/system/applications/:id", element: <ApplicationDetailPage /> }],
    { initialEntries: ["/system/applications/app-a"] },
  );
  render(<RouterProvider router={router} />);
  const user = userEvent.setup();
  await screen.findByLabelText("凭证名称");
  expect(
    screen.queryByRole("button", { name: "放弃本地修改" }),
  ).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "清空输入" })).toBeDisabled();
  let actions = screen.getByRole("group", { name: "表单操作" });
  expect(
    within(actions).getByRole("button", { name: "颁发凭证" }),
  ).toHaveAttribute("type", "submit");
  expect(actions.closest("fieldset")).toBeNull();
  await user.type(screen.getByLabelText("凭证名称"), "draft-credential");
  expect(actions).toHaveTextContent("尚未提交的凭证输入");
  await user.click(screen.getByRole("link", { name: "返回列表" }));
  const leave = await screen.findByRole("alertdialog", {
    name: "离开并清空凭证输入？",
  });
  await user.click(within(leave).getByRole("button", { name: "继续编辑" }));
  await user.click(within(actions).getByRole("button", { name: "清空输入" }));
  expect(screen.getByLabelText("凭证名称")).toHaveValue("");
  expect(screen.getByRole("button", { name: "清空输入" })).toBeDisabled();
  expect(reads).toBe(1);
  expect(writes).toBe(0);
  // 凭证名称清空后，资料草稿仍保留。
  await user.click(screen.getByRole("tab", { name: "应用信息" }));
  expect(
    screen.queryByRole("button", { name: "放弃本地修改" }),
  ).not.toBeInTheDocument();
  await user.type(screen.getByLabelText("应用名称"), "-draft");
  await user.click(screen.getByRole("tab", { name: "凭证" }));
  expect(screen.getByRole("button", { name: "颁发凭证" })).toBeEnabled();
  expect(
    screen.queryByRole("button", { name: "放弃本地修改" }),
  ).not.toBeInTheDocument();
  await user.type(screen.getByLabelText("凭证名称"), "another-name");
  await user.click(screen.getByRole("button", { name: "清空输入" }));
  expect(reads).toBe(1);
  expect(writes).toBe(0);
  await user.click(screen.getByRole("tab", { name: "应用信息" }));
  expect(screen.getByLabelText("应用名称")).toHaveValue(`${app.name}-draft`);
  actions = screen.getByRole("group", { name: "表单操作" });
  expect(
    within(actions).getByRole("button", { name: "保存应用信息" }),
  ).toHaveAttribute("type", "submit");
  await user.click(
    within(actions).getByRole("button", { name: "放弃本地修改" }),
  );
  let confirmation = await screen.findByRole("alertdialog", {
    name: "放弃应用本地修改",
  });
  await user.click(within(confirmation).getByRole("button", { name: "取消" }));
  expect(screen.getByLabelText("应用名称")).toHaveValue(`${app.name}-draft`);
  await user.click(
    within(actions).getByRole("button", { name: "放弃本地修改" }),
  );
  confirmation = await screen.findByRole("alertdialog", {
    name: "放弃应用本地修改",
  });
  await user.click(
    within(confirmation).getByRole("button", { name: "重读并放弃修改" }),
  );
  await vi.waitFor(() =>
    expect(screen.getByLabelText("应用名称")).toHaveValue(app.name),
  );
  expect(screen.getByRole("tab", { name: "应用信息" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(
    screen.queryByRole("button", { name: "放弃本地修改" }),
  ).not.toBeInTheDocument();
  expect(reads).toBe(2);
  expect(writes).toBe(0);
});

function enableWebLocks() {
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
}
function openApplication() {
  const router = createMemoryRouter(
    [{ path: "/system/applications/:id", element: <ApplicationDetailPage /> }],
    { initialEntries: ["/system/applications/app-a"] },
  );
  render(<RouterProvider router={router} />);
}
function issueResponse() {
  return Response.json(
    {
      credential,
      client_id: "app-a",
      client_secret: "synthetic-once-secret",
      expires_at: null,
    },
    { status: 201 },
  );
}

it("两章独立保留输入，颁发后安全采用新资料基线，保存和放弃资料不清另一章", async () => {
  enableWebLocks();
  const app = application();
  const patches: unknown[] = [];
  let issues = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      if (input.endsWith("/csrf")) return Response.json({ csrf_token: "csrf" });
      if (input.endsWith("/credentials") && options?.method === "POST") {
        issues += 1;
        app.revision += 1;
        app.credentials = [credential];
        app.credential_total = 1;
        return issueResponse();
      }
      if (options?.method === "PATCH") {
        patches.push(JSON.parse(String(options.body)));
        app.revision += 1;
        app.name = "测试应用-draft";
        return Response.json(app);
      }
      if (input.includes("/credentials?"))
        return Response.json({
          items: app.credentials,
          total: app.credential_total,
        });
      return Response.json(app);
    }),
  );
  openApplication();
  const user = userEvent.setup();
  await user.type(await screen.findByLabelText("凭证名称"), "first-key");
  await user.click(screen.getByRole("tab", { name: "应用信息" }));
  await user.type(screen.getByLabelText("应用名称"), "-draft");
  expect(screen.getByRole("button", { name: "保存应用信息" })).toBeEnabled();
  await user.click(screen.getByRole("tab", { name: "凭证" }));
  expect(screen.getByLabelText("凭证名称")).toBeEnabled();
  await user.click(screen.getByRole("button", { name: "颁发凭证" }));
  const secret = await screen.findByRole("dialog", {
    name: "应用凭证（仅显示一次）",
  });
  await user.click(
    within(secret).getByRole("button", { name: "已安全保存，关闭" }),
  );
  await vi.waitFor(() =>
    expect(screen.getByRole("button", { name: "颁发凭证" })).toBeEnabled(),
  );
  await user.type(screen.getByLabelText("凭证名称"), "next-key");
  await user.click(screen.getByRole("tab", { name: "应用信息" }));
  expect(screen.getByLabelText("应用名称")).toHaveValue("测试应用-draft");
  await user.click(screen.getByRole("button", { name: "保存应用信息" }));
  await vi.waitFor(() =>
    expect(
      screen.queryByRole("button", { name: "放弃本地修改" }),
    ).not.toBeInTheDocument(),
  );
  expect(patches).toEqual([
    { expected_revision: 2, name: "测试应用-draft", description: "隔离测试" },
  ]);
  await user.type(screen.getByLabelText("应用名称"), "-discard");
  await user.click(screen.getByRole("button", { name: "放弃本地修改" }));
  const discard = await screen.findByRole("alertdialog", {
    name: "放弃应用本地修改",
  });
  await user.click(
    within(discard).getByRole("button", { name: "重读并放弃修改" }),
  );
  await vi.waitFor(() =>
    expect(screen.getByLabelText("应用名称")).toHaveValue("测试应用-draft"),
  );
  await user.click(screen.getByRole("tab", { name: "凭证" }));
  expect(screen.getByLabelText("凭证名称")).toHaveValue("next-key");
  expect(issues).toBe(1);
});

it("外部资料变化不更新旧草稿CAS，冲突保留名称", async () => {
  enableWebLocks();
  const app = application();
  const patches: unknown[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      if (input.endsWith("/csrf")) return Response.json({ csrf_token: "csrf" });
      if (input.endsWith("/credentials") && options?.method === "POST") {
        app.revision = 3;
        app.name = "远端资料名称";
        app.credentials = [credential];
        app.credential_total = 1;
        return issueResponse();
      }
      if (options?.method === "PATCH") {
        patches.push(JSON.parse(String(options.body)));
        return Response.json(
          { error: { code: "REVISION_CONFLICT", message: "修订冲突" } },
          { status: 409 },
        );
      }
      if (input.includes("/credentials?"))
        return Response.json({
          items: app.credentials,
          total: app.credential_total,
        });
      return Response.json(app);
    }),
  );
  openApplication();
  const user = userEvent.setup();
  await screen.findByLabelText("凭证名称");
  await user.click(screen.getByRole("tab", { name: "应用信息" }));
  await user.type(screen.getByLabelText("应用名称"), "-local");
  await user.click(screen.getByRole("tab", { name: "凭证" }));
  await user.type(screen.getByLabelText("凭证名称"), "new-key");
  await user.click(screen.getByRole("button", { name: "颁发凭证" }));
  const secret = await screen.findByRole("dialog", {
    name: "应用凭证（仅显示一次）",
  });
  await user.click(
    within(secret).getByRole("button", { name: "已安全保存，关闭" }),
  );
  await user.click(screen.getByRole("tab", { name: "应用信息" }));
  expect(
    await screen.findByText(/应用信息已被其他操作更新/),
  ).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "保存应用信息" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "REVISION_CONFLICT",
  );
  expect(patches).toEqual([
    { expected_revision: 1, name: "测试应用-local", description: "隔离测试" },
  ]);
  expect(screen.getByLabelText("应用名称")).toHaveValue("测试应用-local");
});

it("凭证结果未知不会因资料保存重挂写入状态或重复签发", async () => {
  enableWebLocks();
  const app = application();
  let issues = 0;
  const patches: unknown[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      if (input.endsWith("/csrf")) return Response.json({ csrf_token: "csrf" });
      if (input.endsWith("/credentials") && options?.method === "POST") {
        issues += 1;
        app.revision = 2;
        app.credentials = [credential];
        app.credential_total = 1;
        throw new TypeError("network failed");
      }
      if (options?.method === "PATCH") {
        patches.push(JSON.parse(String(options.body)));
        app.revision = 3;
        app.name = "测试应用-saved";
        return Response.json(app);
      }
      if (input.includes("/credentials?"))
        return Response.json({
          items: app.credentials,
          total: app.credential_total,
        });
      return Response.json(app);
    }),
  );
  openApplication();
  const user = userEvent.setup();
  await screen.findByLabelText("凭证名称");
  await user.click(screen.getByRole("tab", { name: "应用信息" }));
  await user.type(screen.getByLabelText("应用名称"), "-saved");
  await user.click(screen.getByRole("tab", { name: "凭证" }));
  await user.type(screen.getByLabelText("凭证名称"), "unknown-key");
  await user.click(screen.getByRole("button", { name: "颁发凭证" }));
  await screen.findByText("写入结果尚未确认；请核验，不要重复提交。");
  await user.click(screen.getByRole("button", { name: "核验最新状态" }));
  await user.click(screen.getByRole("tab", { name: "应用信息" }));
  await user.click(screen.getByRole("button", { name: "保存应用信息" }));
  await vi.waitFor(() =>
    expect(
      screen.queryByRole("button", { name: "放弃本地修改" }),
    ).not.toBeInTheDocument(),
  );
  await user.click(screen.getByRole("tab", { name: "凭证" }));
  expect(screen.getByRole("button", { name: "颁发凭证" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "清空输入" })).toBeDisabled();
  expect(screen.getByLabelText("凭证名称")).toHaveValue("unknown-key");
  await user.click(screen.getByRole("button", { name: "核验最新状态" }));
  expect(issues).toBe(1);
  expect(patches).toEqual([
    { expected_revision: 2, name: "测试应用-saved", description: "隔离测试" },
  ]);
  expect(screen.getByRole("button", { name: "颁发凭证" })).toBeDisabled();
});

it("资料结果未知只能核验，不能通过放弃或另章修订重新开放PATCH", async () => {
  enableWebLocks();
  const app = application();
  let patches = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      if (input.endsWith("/csrf")) return Response.json({ csrf_token: "csrf" });
      if (options?.method === "PATCH") {
        patches += 1;
        throw new TypeError("network failed");
      }
      if (input.endsWith("/credentials") && options?.method === "POST") {
        app.revision = 2;
        return issueResponse();
      }
      if (input.includes("/credentials?"))
        return Response.json({ items: [], total: 0 });
      return Response.json(app);
    }),
  );
  openApplication();
  const user = userEvent.setup();
  await screen.findByLabelText("凭证名称");
  await user.click(screen.getByRole("tab", { name: "应用信息" }));
  await user.type(screen.getByLabelText("应用名称"), "-unknown");
  await user.click(screen.getByRole("button", { name: "保存应用信息" }));
  await screen.findByText("写入结果尚未确认；请核验，不要重复提交。");
  expect(screen.getByRole("button", { name: "放弃本地修改" })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "放弃本地修改" }));
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  await user.click(screen.getByRole("tab", { name: "凭证" }));
  await user.type(screen.getByLabelText("凭证名称"), "new-key");
  await user.click(screen.getByRole("button", { name: "颁发凭证" }));
  const secret = await screen.findByRole("dialog", {
    name: "应用凭证（仅显示一次）",
  });
  await user.click(
    within(secret).getByRole("button", { name: "已安全保存，关闭" }),
  );
  await user.click(screen.getByRole("tab", { name: "应用信息" }));
  expect(screen.getByRole("button", { name: "保存应用信息" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "放弃本地修改" })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "核验最新状态" }));
  expect(patches).toBe(1);
});

it("禁用确认打开后资料重读使确认失效，不发送DELETE", async () => {
  enableWebLocks();
  const app = application();
  app.credentials = [credential];
  app.credential_total = 1;
  let finishPatch: (value: Response) => void = () => {};
  const patch = new Promise<Response>((resolve) => {
    finishPatch = resolve;
  });
  let deletes = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      if (input.endsWith("/csrf")) return Response.json({ csrf_token: "csrf" });
      if (options?.method === "PATCH") return patch;
      if (options?.method === "DELETE") {
        deletes += 1;
        return new Response(null, { status: 204 });
      }
      if (input.includes("/credentials?"))
        return Response.json({ items: app.credentials, total: 1 });
      return Response.json(app);
    }),
  );
  openApplication();
  const user = userEvent.setup();
  await screen.findByLabelText("凭证名称");
  await user.click(screen.getByRole("tab", { name: "应用信息" }));
  await user.type(screen.getByLabelText("应用名称"), "-saved");
  await user.click(screen.getByRole("button", { name: "保存应用信息" }));
  await user.click(screen.getByRole("tab", { name: "凭证" }));
  await user.click(screen.getByRole("button", { name: "禁用凭证" }));
  const dialog = await screen.findByRole("alertdialog", {
    name: "禁用应用凭证",
  });
  expect(
    within(dialog).getByRole("button", { name: "确认禁用" }),
  ).toBeEnabled();
  app.revision = 2;
  app.name = "测试应用-saved";
  await act(async () => {
    finishPatch(Response.json(app));
    await patch;
  });
  await vi.waitFor(() =>
    expect(
      screen.queryByRole("alertdialog", { name: "禁用应用凭证" }),
    ).not.toBeInTheDocument(),
  );
  expect(deletes).toBe(0);
});
