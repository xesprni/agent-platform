/** 验证账号类型、本人操作限制和各安全动作的独立原因。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { formatUtcDateTime } from "../../components/date-time/localDateTime";
import { AccountCreatePage } from "./AccountCreatePage";
import { AccountDetailPage } from "./AccountDetailPage";
import { resetSession } from "../auth/session";
import type { Account } from "./contracts";

const auth = {
  can: (permission: string) =>
    ["accounts.read", "accounts.manage"].includes(permission),
  user: {
    id: "admin-a",
    tenant_id: "tenant-a",
    is_admin: true,
    permissions: ["accounts.read", "accounts.manage"],
    mfa_enabled: false,
  },
};
vi.mock("../auth/AuthProvider", () => ({ useAuth: () => auth }));
beforeEach(() => {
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
});
afterEach(() => {
  cleanup();
  resetSession();
  vi.unstubAllGlobals();
});
function account(id = "target-a"): Account {
  return {
    id,
    username: "operator",
    display_name: "业务账号",
    kind: "human",
    is_admin: false,
    enabled: true,
    credential_state: "READY",
    revision: 1,
    roles: [],
    permissions: ["read"],
    mfa_enabled: false,
    created_at: "2026-10-29T00:00:00Z",
    last_login_at: null,
  };
}
function authResponse(input: string) {
  if (input.endsWith("/csrf"))
    return Response.json({ csrf_token: "synthetic-csrf" });
  return null;
}
it("开通账号默认普通类型且不请求角色目录，激活秘密只展示一次", async () => {
  const paths: string[] = [];
  const bodies: unknown[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      paths.push(input);
      const response = authResponse(input);
      if (response) return response;
      if (options?.method === "POST") {
        bodies.push(JSON.parse(String(options.body)));
        return Response.json(
          {
            account: { ...account(), credential_state: "INVITED" },
            activation_token: "synthetic-activation",
            expires_at: "2026-10-29T16:30:00",
          },
          { status: 201 },
        );
      }
      return Response.json({ items: [], total: 0 });
    }),
  );
  const router = createMemoryRouter(
    [{ path: "/system/accounts/new", element: <AccountCreatePage /> }],
    { initialEntries: ["/system/accounts/new"] },
  );
  render(<RouterProvider router={router} />);
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("用户名"), "operator");
  await user.type(screen.getByLabelText("显示名"), "业务账号");
  expect(screen.queryByLabelText("当前密码")).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "开通并生成激活凭证" }));
  const dialog = await screen.findByRole("dialog", { name: "一次性激活凭证" });
  expect(dialog).toHaveTextContent("synthetic-activation");
  expect(dialog).toHaveTextContent(formatUtcDateTime("2026-10-29T16:30:00Z"));
  expect(bodies).toEqual([
    {
      username: "operator",
      display_name: "业务账号",
      is_admin: false,
      operation_id: expect.any(String),
    },
  ]);
  expect(paths.some((path) => path.includes("/roles"))).toBe(false);
  expect(paths.some((path) => path.endsWith("/reauthenticate"))).toBe(false);
  await user.click(
    within(dialog).getByRole("button", { name: "已安全保存，关闭" }),
  );
  expect(screen.queryByText("synthetic-activation")).not.toBeInTheDocument();
});
it("管理员变更他人账号类型时使用PATCH和所见修订", async () => {
  let current = account();
  const bodies: unknown[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      const response = authResponse(input);
      if (response) return response;
      if (options?.method === "PATCH") {
        bodies.push(JSON.parse(String(options.body)));
        current = { ...current, is_admin: true, revision: 2 };
      }
      return Response.json(current);
    }),
  );
  const router = createMemoryRouter(
    [{ path: "/system/accounts/:id", element: <AccountDetailPage /> }],
    { initialEntries: ["/system/accounts/target-a"] },
  );
  render(<RouterProvider router={router} />);
  const user = userEvent.setup();
  await screen.findByRole("heading", { name: "业务账号" });
  await user.click(screen.getByRole("combobox", { name: "账号类型" }));
  await user.click(screen.getByRole("option", { name: "管理员" }));
  expect(screen.queryByLabelText("当前密码")).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "保存修改" }));
  await vi.waitFor(() =>
    expect(bodies).toEqual([
      { display_name: "业务账号", expected_revision: 1, is_admin: true },
    ]),
  );
  expect(
    screen.queryByRole("tab", { name: "角色与权限" }),
  ).not.toBeInTheDocument();
});
it("本人账号类型不能编辑，显示名仍可编辑", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({ ...account(auth.user.id), is_admin: true }),
    ),
  );
  const router = createMemoryRouter(
    [{ path: "/system/accounts/:id", element: <AccountDetailPage /> }],
    { initialEntries: ["/system/accounts/admin-a"] },
  );
  render(<RouterProvider router={router} />);
  expect(
    await screen.findByRole("combobox", { name: "账号类型" }),
  ).toBeDisabled();
  expect(screen.getByLabelText("显示名")).toBeEnabled();
  await userEvent.setup().click(screen.getByRole("tab", { name: "安全动作" }));
  expect(
    screen.getByRole("link", { name: "前往个人安全修改本人密码" }),
  ).toHaveAttribute("href", "/settings/security");
  expect(
    screen.queryByRole("button", { name: "生成一次性密码重置凭证" }),
  ).not.toBeInTheDocument();
});

const securityActions = [
  {
    field: "启停原因",
    button: "停用账号",
    endpoint: "disable",
    reason: "账号即将停用",
  },
  {
    field: "重置原因",
    button: "生成一次性密码重置凭证",
    endpoint: "reset-password",
    reason: "用户遗忘密码",
  },
  {
    field: "MFA 恢复原因",
    button: "签发受限 MFA 恢复凭证",
    endpoint: "recover-mfa",
    reason: "用户遗失验证器和恢复码",
  },
];

it.each(securityActions)(
  "填写$field只修改本项，提交并重读后保留其他原因",
  async ({ field, button, endpoint, reason }) => {
    let current = { ...account(), mfa_enabled: true };
    const writes: { path: string; body: unknown }[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (path: string, options?: RequestInit) => {
        const response = authResponse(path);
        if (response) return response;
        if (options?.method === "POST") {
          writes.push({ path, body: JSON.parse(String(options.body)) });
          current = {
            ...current,
            revision: 2,
            enabled: !path.endsWith("/disable"),
          };
          if (path.endsWith("/disable")) return Response.json(current);
          return Response.json({
            [path.endsWith("/reset-password")
              ? "reset_token"
              : "recovery_token"]: "synthetic-token",
            expires_at: "2026-10-30T00:30:00+08:00",
          });
        }
        return Response.json(current);
      }),
    );
    const router = createMemoryRouter(
      [{ path: "/system/accounts/:id", element: <AccountDetailPage /> }],
      { initialEntries: ["/system/accounts/target-a"] },
    );
    render(<RouterProvider router={router} />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("tab", { name: "安全动作" }));
    await user.type(screen.getByLabelText(field), reason);
    for (const other of securityActions.filter(
      (action) => action.field !== field,
    )) {
      const input = screen.getByLabelText(other.field);
      expect(input).toHaveValue("");
      await user.type(input, other.reason);
    }
    await user.click(screen.getByRole("tab", { name: "基本资料" }));
    expect(screen.getByRole("button", { name: "保存修改" })).toBeDisabled();
    await user.click(screen.getByRole("tab", { name: "安全动作" }));
    await user.click(screen.getByRole("button", { name: button }));
    await screen.findByText("2");
    expect(writes).toEqual([
      {
        path: expect.stringMatching(`/accounts/target-a/${endpoint}$`),
        body: expect.objectContaining({ expected_revision: 1, reason }),
      },
    ]);
    if (endpoint !== "disable") {
      const dialog = await screen.findByRole("dialog");
      expect(dialog).toHaveTextContent(
        formatUtcDateTime("2026-10-29T16:30:00Z"),
      );
      await user.click(
        within(dialog).getByRole("button", { name: "已安全保存，关闭" }),
      );
    }
    for (const action of securityActions) {
      expect(screen.getByRole("textbox", { name: action.field })).toHaveValue(
        action.field === field ? "" : action.reason,
      );
    }
  },
);
