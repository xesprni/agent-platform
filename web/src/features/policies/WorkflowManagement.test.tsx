/** 目录筛选与状态操作使用真实组件；仅隔离服务端数据传输。 */
import { beforeEach, afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { PolicyList } from "./PolicyList";
import { emptyBundle } from "./api";
import { chooseSelect, findSelectOption } from "../../test-support/select";
const access = vi.hoisted(() => ({ publish: true }));
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "u", tenant_id: "t" },
    can: (permission: string) => permission !== "publish" || access.publish,
  }),
}));
let businessDomain: string | null;
let paused: boolean;
let published: boolean;
let calls: {
  path: string;
  body: Record<string, unknown> | undefined;
  method: string;
}[];
beforeEach(() => {
  access.publish = true;
  businessDomain = null;
  paused = false;
  published = true;
  calls = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      const path = String(input).replace("/admin/riskcenter", "");
      const method = options?.method ?? "GET";
      const body = options?.body ? JSON.parse(String(options.body)) : undefined;
      calls.push({ path, method, body });
      const row = {
        id: "p",
        name: "订单风控",
        scenario: "order.withdraw",
        business_domain: businessDomain,
        description: "提现处理流程",
        active_version: published ? 1 : null,
        paused,
        lifecycle_revision: paused ? 2 : 1,
        status: published ? (paused ? "PAUSED" : "PUBLISHED") : "UNPUBLISHED",
        created_at: "2026-12-04T00:00:00Z",
      };
      if (path.startsWith("/policies?"))
        return Response.json({ items: [row], total: 100 });
      if (path === "/policies/p/business-domain") {
        if (businessDomain !== body?.expected_business_domain)
          return Response.json(
            { error: { code: "REVISION_CONFLICT", message: "业务域已更改" } },
            { status: 409 },
          );
        businessDomain = String(body?.business_domain);
        return Response.json({ ...row, business_domain: businessDomain });
      }
      if (path === "/policies/p/state") {
        paused = Boolean(body?.paused);
        return Response.json({
          ...row,
          paused,
          status: paused ? "PAUSED" : "PUBLISHED",
          lifecycle_revision: 2,
        });
      }
      if (path.startsWith("/policies/p/operations?"))
        return Response.json({
          items: [
            {
              id: "op",
              action: "policy.pause",
              actor: "admin",
              outcome: "success",
              created_at: row.created_at,
            },
          ],
          total: 1,
        });
      if (path.startsWith("/changes?"))
        return Response.json({
          items: [
            {
              id: "approved",
              policy_id: "p",
              revision: 2,
              status: "APPROVED",
              base_version: null,
              bundle: emptyBundle(),
            },
          ],
          total: 1,
        });
      if (path === "/changes/approved/publish") {
        published = true;
        return Response.json({ id: "publication" });
      }
      throw new Error(`未声明请求 ${path}`);
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
function mount(path = "/policies") {
  const router = createMemoryRouter(
    [{ path: "/policies", element: <PolicyList /> }],
    { initialEntries: [path] },
  );
  render(<RouterProvider router={router} />);
  return router;
}
it("六列显示，按名称和归属业务搜索时页码归零，刷新保留筛选", async () => {
  const router = mount("/policies?page=3");
  await screen.findByText("订单风控");
  expect(
    screen.getAllByRole("columnheader").map((item) => item.textContent),
  ).toEqual([
    "流程名称",
    "归属业务",
    "流程说明",
    "流程状态",
    "创建时间",
    "操作",
  ]);
  expect(screen.getByText("未归类")).toBeInTheDocument();
  expect(screen.queryByText("order.withdraw")).toBeNull();
  await findSelectOption("归属业务", "全部业务域");
  expect(
    screen.getAllByRole("option").map((option) => option.textContent),
  ).toEqual([
    "全部业务域",
    "account",
    "crm",
    "promotion",
    "order",
    "transaction",
    "wallet",
    "support",
    "affiliate",
    "credit",
  ]);
  await chooseSelect("归属业务", "wallet");
  expect(screen.getByText("已发布")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("流程名称"), {
    target: { value: "订单" },
  });
  fireEvent.click(screen.getByRole("button", { name: "搜索" }));
  await waitFor(() =>
    expect(
      calls.some(
        (call) =>
          call.path.includes("name=%E8%AE%A2%E5%8D%95") &&
          call.path.includes("business_domain=wallet") &&
          call.path.includes("offset=0"),
      ),
    ).toBe(true),
  );
  expect(new URLSearchParams(router.state.location.search).has("page")).toBe(
    false,
  );
  fireEvent.click(screen.getByRole("button", { name: "刷新" }));
  expect(
    new URLSearchParams(router.state.location.search).get("business_domain"),
  ).toBe("wallet");
  fireEvent.click(screen.getByRole("button", { name: "重置" }));
  await waitFor(() => expect(router.state.location.search).toBe(""));
});
it("暂停携带所见版本和原因，操作日志读取真实接口", async () => {
  mount();
  await screen.findByText("订单风控");
  fireEvent.click(screen.getByRole("button", { name: "暂停" }));
  const dialog = screen.getByRole("alertdialog");
  expect(
    within(dialog).getByRole("button", { name: "确认暂停" }),
  ).toBeDisabled();
  fireEvent.change(within(dialog).getByLabelText("操作原因"), {
    target: { value: "维护下游服务" },
  });
  fireEvent.click(within(dialog).getByRole("button", { name: "确认暂停" }));
  await screen.findByText("已暂停");
  expect(calls.find((call) => call.method === "PATCH")?.body).toEqual({
    expected_revision: 1,
    expected_active_version: 1,
    paused: true,
    reason: "维护下游服务",
  });
  expect(screen.getByRole("button", { name: "发布" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "操作日志" }));
  expect(
    await screen.findByRole("table", { name: "流程操作日志" }),
  ).toHaveTextContent("暂停流程");
  expect(screen.getByText("admin")).toBeInTheDocument();
});
it("未发布显示创建完成，发布只提交已审核候选", async () => {
  published = false;
  mount();
  await screen.findByText("未发布（创建完成）");
  fireEvent.click(screen.getByRole("button", { name: "发布" }));
  await chooseSelect("已审核版本", "approved · r2");
  fireEvent.click(screen.getByRole("button", { name: "确认发布" }));
  await screen.findByText("已发布");
  const request = calls.find(
    (call) => call.path === "/changes/approved/publish",
  );
  expect(request?.body?.idempotency_key).toEqual(expect.any(String));
  expect(calls.some((call) => call.path.includes("status=APPROVED"))).toBe(
    true,
  );
});
it("无发布权限只显示日志，不展示暂停或发布动作", async () => {
  access.publish = false;
  mount();
  await screen.findByText("订单风控");
  expect(
    screen.queryByRole("button", { name: "暂停" }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "发布" }),
  ).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "操作日志" })).toBeInTheDocument();
});

it("业务归类比较原归属，冲突后先刷新再允许新修改", async () => {
  mount();
  await screen.findByText("未归类");
  fireEvent.click(screen.getByRole("button", { name: "设置业务域" }));
  await chooseSelect("目标业务域", "account");
  businessDomain = "wallet";
  fireEvent.click(screen.getByRole("button", { name: "保存业务域" }));
  await screen.findByText(/业务域已由其他人更改/);
  expect(calls.filter((x) => x.method === "PATCH").map((c) => c.body)).toEqual([
    { business_domain: "account", expected_business_domain: null },
  ]);
  fireEvent.click(screen.getByRole("button", { name: "刷新列表" }));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  expect(screen.getByText("wallet")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "设置业务域" }));
  await chooseSelect("目标业务域", "support");
  fireEvent.click(screen.getByRole("button", { name: "保存业务域" }));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  expect(screen.getByText("support")).toBeVisible();
  expect(calls.filter((x) => x.method === "PATCH").at(-1)?.body).toEqual({
    business_domain: "support",
    expected_business_domain: "wallet",
  });
});
