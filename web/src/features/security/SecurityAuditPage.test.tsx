/** 审计筛选与分页均交由服务器，不下载全部事件后在浏览器过滤。 */
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, screen } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { SecurityAuditPage } from "./SecurityAuditPage";
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    can: (permission: string) => permission === "security.audit.read",
  }),
}));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it("深链主体应用Trace与时间进入相同分页请求，应用新筛选时归首页", async () => {
  const paths: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      paths.push(input);
      return Response.json({ items: [], total: 80 });
    }),
  );
  render(
    <MemoryRouter
      initialEntries={[
        "/system/security/audits?page=2&pageSize=10&actor_id=actor-a&application_id=application-a&trace_id=trace-a&created_from=2026-10-28T00%3A00%3A00Z&created_to=2026-10-29T00%3A00%3A00Z",
      ]}
    >
      <SecurityAuditPage />
    </MemoryRouter>,
  );
  await screen.findByText("共 80 条");
  const initial = new URL(paths[0], "http://localhost");
  expect(initial.searchParams.get("offset")).toBe("10");
  for (const [key, value] of Object.entries({
    actor_id: "actor-a",
    application_id: "application-a",
    trace_id: "trace-a",
    created_from: "2026-10-28T00:00:00Z",
    created_to: "2026-10-29T00:00:00Z",
  }))
    expect(initial.searchParams.get(key)).toBe(value);
  const user = userEvent.setup();
  await user.click(screen.getByRole("combobox", { name: "操作" }));
  expect(
    screen.getByRole("option", { name: "请求初始化 Agent 对话存储" }),
  ).toBeVisible();
  expect(
    screen.getByRole("option", { name: "完成 Agent 对话存储初始化" }),
  ).toBeVisible();
  await user.click(screen.getByRole("option", { name: "登录" }));
  await user.click(screen.getByRole("combobox", { name: "结果" }));
  await user.click(screen.getByRole("option", { name: "拒绝" }));
  await user.click(screen.getByRole("button", { name: "应用筛选" }));
  await vi.waitFor(() => expect(paths.at(-1)).toContain("offset=0"));
  expect(
    new URL(paths.at(-1) ?? "", "http://localhost").searchParams.get("action"),
  ).toBe("auth.login");
  expect(
    new URL(paths.at(-1) ?? "", "http://localhost").searchParams.get("outcome"),
  ).toBe("rejected");
});

it("动作和结果显示中文，不呈现证据列或原始证据正文", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({
        items: [
          {
            id: "event-a",
            actor_id: null,
            actor_name: null,
            application_id: null,
            action: "auth.login",
            outcome: "rejected",
            resource_id: null,
            trace_id: null,
            created_at: "2026-10-29T00:00:00Z",
            payload: { private_marker: "hidden-evidence" },
          },
        ],
        total: 1,
      }),
    ),
  );
  render(
    <MemoryRouter>
      <SecurityAuditPage />
    </MemoryRouter>,
  );
  expect(await screen.findByRole("cell", { name: "登录" })).toBeInTheDocument();
  expect(screen.getByRole("cell", { name: "拒绝" })).toBeInTheDocument();
  expect(
    screen.queryByRole("columnheader", { name: "证据" }),
  ).not.toBeInTheDocument();
  expect(screen.queryByText("hidden-evidence")).not.toBeInTheDocument();
  expect(screen.queryByText("auth.login")).not.toBeInTheDocument();
});
it("未知历史动作保留深链筛选机器码，展示受控中文兜底", async () => {
  const paths: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      paths.push(input);
      return Response.json({
        items: [
          {
            id: "event-a",
            actor_id: null,
            actor_name: null,
            application_id: null,
            action: "historical.unknown",
            outcome: "success",
            resource_id: null,
            trace_id: null,
            created_at: "2026-10-29T00:00:00Z",
            payload: {},
          },
        ],
        total: 1,
      });
    }),
  );
  render(
    <MemoryRouter
      initialEntries={["/system/security/audits?action=historical.unknown"]}
    >
      <SecurityAuditPage />
    </MemoryRouter>,
  );
  expect(
    await screen.findByRole("cell", { name: "其他操作" }),
  ).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "应用筛选" }));
  expect(
    new URL(paths.at(-1) ?? "", "http://localhost").searchParams.get("action"),
  ).toBe("historical.unknown");
});
