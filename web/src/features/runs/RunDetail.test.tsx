/** trace 单独授权/失败不能吞掉运行结果；Agent 取消必须进入会话控制服务。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act,
  cleanup,
  within,
  fireEvent,
  screen,
  waitFor } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { RunDetail } from "./RunDetail";
const auth = vi.hoisted(() => ({ permissions: ["read"] }));
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    can: (permission: string) => auth.permissions.includes(permission),
  }),
}));
const requests: string[] = [];
let kind: string;
let status: string;
let trace: unknown;
beforeEach(() => {
  auth.permissions = ["read"];
  requests.length = 0;
  kind = "POLICY";
  status = "SUCCEEDED";
  trace = undefined;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      const path = String(input);
      requests.push(path);
      if (path.endsWith("/trace"))
        return trace
          ? Response.json(trace)
          : Response.json(
              { error: { code: "FORBIDDEN", message: "无证据权限" } },
              { status: 403 },
            );
      if (path.endsWith("/cancel")) status = "CANCELLED";
      return Response.json({
        id: "run-a",
        business_id: null,
        kind,
        status,
        result: { decision: "结果仍可见" },
      });
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
function mount(initialEntry = "/runs/run-a") {
  const router = createMemoryRouter(
    [{ path: "/runs/:id", element: <RunDetail /> }],
    { initialEntries: [initialEntry] },
  );
  render(<RouterProvider router={router} />);
  return router;
}
it("READ 用户可查看结果且不请求无权 trace，也无执行按钮", async () => {
  mount();
  await screen.findByText(/结果仍可见/);
  expect(requests).not.toContain("/admin/platform/runs/run-a/trace");
  expect(screen.getByText(/当前账号无数据读取权限/)).toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "取消运行" }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "执行回放" }),
  ).not.toBeInTheDocument();
});
it("trace 的 403 单独展示，保留正常摘要", async () => {
  auth.permissions = ["read", "data.read"];
  mount();
  await screen.findByText(/结果仍可见/);
  expect(requests).not.toContain("/admin/platform/runs/run-a/trace");
  fireEvent.click(await screen.findByRole("tab", { name: "节点证据" }));
  await screen.findByText(/无证据权限/);
  expect(screen.getByText(/结果仍可见/)).toBeInTheDocument();
  expect(screen.getAllByText("成功").length).toBeGreaterThan(0);
});
it("Agent 使用专用取消接口并刷新服务端状态", async () => {
  auth.permissions = ["read", "execute"];
  kind = "AGENT";
  status = "RUNNING";
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "取消运行" }));
  fireEvent.click(screen.getByRole("button", { name: "确认取消运行" }));
  await waitFor(() =>
    expect(screen.getAllByText("已取消").length).toBeGreaterThan(0),
  );
  expect(requests).toContain("/admin/platform/agent-runs/run-a/cancel");
  expect(requests).not.toContain("/admin/platform/runs/run-a/cancel");
  await waitFor(() =>
    expect(
      screen.queryByRole("button", { name: "取消运行" }),
    ).not.toBeInTheDocument(),
  );
});

it("Workflow Trace 汇总成功、跳过和异常，可选择节点查看原始证据", async () => {
  kind = "RULE";
  status = "RUNNING";
  auth.permissions = ["read", "data.read", "execute"];
  trace = {
    workflow: {
      input: { amount: 120 },
      source_kind: "HTTP",
      attempt: 1,
      unrecorded_nodes: ["finish"],
      trace_truncated: true,
    },
    trace: [
      { node_id: "load", status: "OK", elapsed_ms: 91 },
      { node_id: "branch", status: "SKIPPED", elapsed_ms: 0 },
      {
        node_id: "notify",
        status: "ERROR",
        elapsed_ms: 6,
        error_code: "TIMEOUT",
      },
    ],
  };
  mount("/runs/run-a?view=nodes");
  expect(
    await screen.findByRole("heading", { name: "Workflow 运行 Trace" }),
  ).toBeVisible();
  const log = within(
    await screen.findByRole("table", { name: "逐节点运行日志" }),
  );
  expect(screen.getByText("load · 91 ms")).toBeVisible();
  expect(log.getByText("TIMEOUT")).toBeVisible();
  expect(screen.getByText("HTTP 入口")).toBeVisible();
  expect(screen.getByText(/暂无 Trace 的节点：finish/)).toBeVisible();
  expect(screen.getByText(/记录容量上限/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "入口输入快照" }));
  expect(await screen.findByText(/"amount"/)).toBeVisible();
  expect(screen.getByText("跳过节点")).toBeVisible();
  expect(screen.getByText("异常节点")).toBeVisible();
  fireEvent.click(log.getByRole("button", { name: "notify" }));
  expect(screen.getByRole("region", { name: "节点 notify" })).toBeVisible();
  expect(
    screen.queryByRole("button", { name: "快照回放" }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "取消运行" }),
  ).not.toBeInTheDocument();
});

const receiptSummary = {
  execution_id: "execution-a",
  run_id: "run-a",
  business_id: null,
  connection_id: "source",
  connection_revision: 1,
  status: "OUTCOME_UNKNOWN",
  completion_state: "unknown",
  error_code: "DATABASE_OUTCOME_UNKNOWN",
  source_error_code: null,
  created_at: "2026-10-27T12:00:00+00:00",
  observed_at: null,
};

it.each(["click", "deep-link"])(
  "%s进入回执Tab即读取目录，选择单项才GET详情；无需data.read",
  async (entry) => {
    auth.permissions = ["read", "execute"];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, options?: RequestInit) => {
        expect(options?.method ?? "GET").toBe("GET");
        requests.push(url);
        if (url.includes("/database-executions?"))
          return Response.json({ items: [receiptSummary], total: 1 });
        if (url.includes("/database-executions/"))
          return Response.json({ ...receiptSummary, result: null });
        return Response.json({
          id: "run-a",
          business_id: null,
          kind: "AGENT",
          status: "SUCCEEDED",
          result: { decision: "结果仍可见" },
        });
      }),
    );
    mount(entry === "deep-link" ? "/runs/run-a?view=tools" : "/runs/run-a");
    const tab = await screen.findByRole("tab", { name: "数据库执行回执" });
    if (entry === "click") {
      expect(
        requests.filter((path) => path.includes("/database-executions")),
      ).toEqual([]);
      fireEvent.click(tab);
    }
    fireEvent.click(
      await screen.findByRole("button", { name: "读取回执详情" }),
    );
    const drawer = await screen.findByRole("dialog", {
      name: "数据库执行回执详情",
    });
    await within(drawer).findByText("DATABASE_OUTCOME_UNKNOWN");
    expect(
      screen.queryByRole("button", { name: "核验数据库执行回执" }),
    ).not.toBeInTheDocument();
    expect(
      requests.filter((path) => path.includes("/database-executions")),
    ).toEqual([
      "/admin/platform/database-executions?run_id=run-a&offset=0&limit=25",
      "/admin/platform/database-executions/execution-a",
    ]);
    expect(requests).not.toContain("/admin/platform/runs/run-a/trace");
    fireEvent.click(within(drawer).getByRole("button", { name: "关闭侧栏" }));
    expect(
      screen.getByRole("region", { name: "数据库执行回执目录" }),
    ).toBeInTheDocument();
  },
);

it("保留章节的路由切换立即中止详情并移除Portal，回到tools自动重读目录", async () => {
  auth.permissions = ["read", "execute"];
  let finish: ((response: Response) => void) | undefined;
  let detailSignal: AbortSignal | null | undefined;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      requests.push(url);
      if (url.includes("/database-executions?"))
        return Response.json({ items: [receiptSummary], total: 1 });
      if (url.includes("/database-executions/")) {
        detailSignal = options?.signal;
        return new Promise<Response>((resolve) => {
          finish = resolve;
        });
      }
      return Response.json({
        id: "run-a",
        business_id: null,
        kind: "AGENT",
        status: "SUCCEEDED",
        result: { decision: "结果仍可见" },
      });
    }),
  );
  const router = mount("/runs/run-a?view=tools");
  fireEvent.click(await screen.findByRole("button", { name: "读取回执详情" }));
  await waitFor(() => expect(detailSignal).toBeDefined());
  expect(
    screen.getByRole("dialog", { name: "数据库执行回执详情" }),
  ).toBeInTheDocument();
  await act(async () => {
    await router.navigate("/runs/run-a");
  });
  expect(detailSignal?.aborted).toBe(true);
  expect(
    screen.queryByRole("dialog", { hidden: true }),
  ).not.toBeInTheDocument();
  expect(document.body.style.overflow).not.toBe("hidden");
  await act(async () =>
    finish?.(Response.json({ ...receiptSummary, result: null })),
  );
  expect(
    screen.queryByText("DATABASE_OUTCOME_UNKNOWN"),
  ).not.toBeInTheDocument();
  expect(
    requests.filter((path) => path.includes("/database-executions")),
  ).toHaveLength(2);
  await act(async () => {
    await router.navigate("/runs/run-a?view=tools");
  });
  await screen.findByRole("region", { name: "数据库执行回执目录" });
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(
    requests.filter((path) => path.includes("/database-executions")),
  ).toEqual([
    "/admin/platform/database-executions?run_id=run-a&offset=0&limit=25",
    "/admin/platform/database-executions/execution-a",
    "/admin/platform/database-executions?run_id=run-a&offset=0&limit=25",
  ]);
});

it("无execute权限的tools深链不请求回执，保留就地权限说明", async () => {
  kind = "AGENT";
  mount("/runs/run-a?view=tools");
  await screen.findByText("核验数据库执行回执需要执行权限。");
  expect(
    requests.filter((path) => path.includes("/database-executions")),
  ).toEqual([]);
  expect(
    screen.queryByRole("button", { name: "核验数据库执行回执" }),
  ).not.toBeInTheDocument();
});
