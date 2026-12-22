/** 账号目录验证真实分页参数与明确权限；不代表后端权限隔离验收。 */
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AccountsPage } from "./AccountsPage";
const access = {
  can: (permission: string): boolean => permission === "accounts.read",
  user: { id: "user-a", tenant_id: "tenant-a", permissions: ["accounts.read"] },
};
vi.mock("../auth/AuthProvider", () => ({ useAuth: () => access }));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it("第2页切容量回首页，实际请求limit/offset同步改变", async () => {
  const paths: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      paths.push(input);
      return Response.json({ items: [], total: 60 });
    }),
  );
  render(
    <MemoryRouter
      initialEntries={["/system/accounts?page=2&pageSize=10&search=operator"]}
    >
      <AccountsPage />
    </MemoryRouter>,
  );
  await screen.findByText("共 60 条");
  expect(paths[0]).toContain("limit=10&offset=10");
  const user = userEvent.setup();
  await user.click(screen.getByRole("combobox", { name: "每页条数" }));
  await user.click(screen.getByRole("option", { name: "50 条/页" }));
  await vi.waitFor(() => expect(paths.at(-1)).toContain("limit=50&offset=0"));
  expect(paths.at(-1)).toContain("search=operator");
});
it("普通read不开放账号目录，直接URL也不发读取请求", async () => {
  const prior = access.can;
  access.can = (permission) => permission === "read";
  const fetcher = vi.fn();
  vi.stubGlobal("fetch", fetcher);
  render(
    <MemoryRouter>
      <AccountsPage />
    </MemoryRouter>,
  );
  expect(screen.getByRole("status")).toHaveTextContent("accounts.read");
  expect(fetcher).not.toHaveBeenCalled();
  access.can = prior;
});
it("账号类型显示固定两类，筛选发送is_admin而非历史角色编号", async () => {
  const paths: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      paths.push(input);
      return Response.json({
        items: [
          {
            id: "member-a",
            username: "operator",
            display_name: "业务账号",
            kind: "human",
            is_admin: false,
            enabled: true,
            credential_state: "READY",
            revision: 1,
            roles: [
              {
                id: "legacy-role",
                code: "legacy",
                name: "旧角色",
                enabled: true,
              },
            ],
            permissions: ["read", "edit"],
            mfa_enabled: false,
            created_at: "2026-10-29T00:00:00Z",
            last_login_at: null,
          },
        ],
        total: 1,
      });
    }),
  );
  render(
    <MemoryRouter>
      <AccountsPage />
    </MemoryRouter>,
  );
  expect(
    await screen.findByRole("cell", { name: "普通账号" }),
  ).toBeInTheDocument();
  expect(
    screen.queryByRole("columnheader", { name: "角色" }),
  ).not.toBeInTheDocument();
  expect(screen.queryByText("旧角色")).not.toBeInTheDocument();
  const user = userEvent.setup();
  await user.click(screen.getByRole("combobox", { name: "账号类型" }));
  await user.click(screen.getByRole("option", { name: "管理员" }));
  await vi.waitFor(() => expect(paths.at(-1)).toContain("is_admin=true"));
  expect(paths.at(-1)).not.toContain("role_id");
});
