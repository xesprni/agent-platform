/** 验证策略目录、运行筛选与 URL 的完整交互，不依赖组件内部状态。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { chooseSelect } from "../../test-support/select";
import { RunsPage } from "./RunsPage";
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    can: () => true,
    user: { id: "user", tenant_id: "tenant" },
  }),
}));
let reads: string[];
let failDirectory = false;
let emptyDirectory = false;
const policies = Array.from({ length: 26 }, (_, index) => ({
  id: `policy-${index}`,
  name: `测试策略${index}`,
}));
function mount(path: string) {
  const router = createMemoryRouter(
    [{ path: "/runs", element: <RunsPage /> }],
    { initialEntries: [path] },
  );
  render(<RouterProvider router={router} />);
  return router;
}
beforeEach(() => {
  reads = [];
  failDirectory = false;
  emptyDirectory = false;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      const url = new URL(String(input), "http://test");
      reads.push(url.pathname + url.search);
      if (url.pathname === "/admin/riskcenter/policies") {
        if (failDirectory)
          return Response.json(
            { error: { code: "UNAVAILABLE", message: "策略目录读取失败" } },
            { status: 503 },
          );
        const offset = Number(url.searchParams.get("offset"));
        return Response.json({
          items: emptyDirectory ? [] : policies.slice(offset, offset + 25),
          total: emptyDirectory ? 0 : policies.length,
        });
      }
      if (url.pathname.startsWith("/admin/riskcenter/policies/"))
        return Response.json(
          policies.find((x) => x.id === url.pathname.split("/").at(-1)),
        );
      const policy = policies.find(
        (x) => x.id === url.searchParams.get("policy_id"),
      );
      return Response.json({
        items: [
          {
            id: "run-filtered",
            business_id: "order-filtered",
            status: "SUCCEEDED",
            kind: "RULE",
            policy_name: policy?.name ?? null,
          },
          {
            id: "second-run",
            business_id: "order-second",
            status: "SUCCEEDED",
            kind: "RULE",
            policy_name: policy?.name ?? null,
          },
        ],
        total: policy ? (url.searchParams.has("status") ? 51 : 75) : 150,
      });
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it("选择策略重置页码，保留状态与容量，分页和返回来源携带策略", async () => {
  const router = mount("/runs?kind=RULE&status=SUCCEEDED&pageSize=50&page=3");
  await chooseSelect("Workflow 筛选", "测试策略1");
  await waitFor(() =>
    expect(reads).toContain(
      "/admin/riskcenter/runs?offset=0&limit=50&status=SUCCEEDED&kind=RULE&policy_id=policy-1",
    ),
  );
  expect(new URLSearchParams(router.state.location.search).has("page")).toBe(
    false,
  );
  expect(
    await screen.findAllByRole("cell", { name: "测试策略1" }),
  ).toHaveLength(2);
  expect(await screen.findByText("75", { exact: true })).toBeVisible();
  expect(screen.getByText("累计执行次数")).toBeVisible();
  expect(screen.getByText("符合筛选")).toBeVisible();
  expect(screen.getByRole("link", { name: "运行 second-r" })).toHaveAttribute(
    "href",
    expect.stringContaining("/runs/second-run?view=nodes"),
  );
  expect(screen.getByRole("columnheader", { name: "Workflow" })).toBeVisible();
  expect(screen.getByRole("link", { name: "运行 run-filt" })).toHaveAttribute(
    "href",
    expect.stringContaining("policy_id%3Dpolicy-1"),
  );
  const nextButtons = screen.getAllByRole("button", { name: "下一页" });
  fireEvent.click(nextButtons[nextButtons.length - 1]);
  await waitFor(() =>
    expect(reads).toContain(
      "/admin/riskcenter/runs?offset=50&limit=50&status=SUCCEEDED&kind=RULE&policy_id=policy-1",
    ),
  );
  await chooseSelect("Workflow 筛选", "请选择 Workflow");
  expect(router.state.location.search).toBe(
    "?kind=RULE&status=SUCCEEDED&pageSize=50",
  );
  expect(
    screen.queryByRole("link", { name: "运行 run-filt" }),
  ).not.toBeInTheDocument();
});
it("深链接与浏览器返回恢复 Workflow 筛选", async () => {
  const router = mount("/runs?policy_id=policy-25");
  await waitFor(() =>
    expect(
      screen.getByRole("combobox", { name: "Workflow 筛选" }),
    ).toHaveTextContent("测试策略25"),
  );
  await chooseSelect("Workflow 筛选", "请选择 Workflow");
  expect(screen.getByText("请选择 Workflow 查看执行记录。")).toBeVisible();
  expect(router.state.location.search).toBe("");
  await act(async () => {
    await router.navigate(-1);
  });
  await waitFor(() =>
    expect(
      screen.getByRole("combobox", { name: "Workflow 筛选" }),
    ).toHaveTextContent("测试策略25"),
  );
});
it("策略选项可翻页，跨目录页仍保留选中策略", async () => {
  mount("/runs?kind=RULE");
  const pages = await screen.findByRole("group", { name: "策略选项分页" });
  fireEvent.click(within(pages).getByRole("button", { name: "下一页" }));
  await chooseSelect("Workflow 筛选", "测试策略25");
  await waitFor(() =>
    expect(reads).toContain(
      "/admin/riskcenter/runs?offset=0&limit=25&kind=RULE&policy_id=policy-25",
    ),
  );
  fireEvent.click(within(pages).getByRole("button", { name: "上一页" }));
  await waitFor(() =>
    expect(
      screen.getByRole("combobox", { name: "Workflow 筛选" }),
    ).toHaveTextContent("测试策略25"),
  );
});
it("目录失败仍能清除已有筛选，重试后恢复可用策略", async () => {
  failDirectory = true;
  mount("/runs?kind=RULE&policy_id=policy-1");
  await screen.findByText(/策略目录读取失败/);
  await chooseSelect("Workflow 筛选", "请选择 Workflow");
  expect(screen.getByText("请选择 Workflow 查看执行记录。")).toBeVisible();
  failDirectory = false;
  fireEvent.click(screen.getByRole("button", { name: "重试" }));
  await chooseSelect("Workflow 筛选", "测试策略2");
  expect(
    await screen.findAllByRole("cell", { name: "测试策略2" }),
  ).toHaveLength(2);
});
it("未选择 Workflow 时不读取跨流程运行记录", async () => {
  emptyDirectory = true;
  mount("/runs");
  await screen.findByText("暂无可选 Workflow。");
  expect(reads.some((path) => path.includes("/runs?"))).toBe(false);
  expect(
    screen.queryByRole("link", { name: "运行 run-filt" }),
  ).not.toBeInTheDocument();
});
