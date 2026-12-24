/** 请求明细真实分页；摘要来自整次运行，翻页和身份切换不能混用旧页。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act,
  cleanup,
  fireEvent,
  screen,
  waitFor,
  within } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import { AgentUsage } from "./AgentUsage";
import type { AgentUsageData } from "./managementContracts";
import { chooseSelect } from "../../test-support/select";

const access = vi.hoisted(() => ({ allowed: true, userId: "user" }));
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    can: () => access.allowed,
    user: { id: access.userId, tenant_id: "tenant" },
  }),
}));

interface UsagePageOptions {
  runId?: string;
  offset?: number;
  limit?: number;
  total?: number;
  notice?: string;
}
function usagePage({
  runId = "run",
  offset = 0,
  limit = 25,
  total = 101,
  notice = "整次运行汇总",
}: UsagePageOptions = {}): AgentUsageData {
  return {
    run_id: runId,
    model_reservations: total,
    tool_reservations: 0,
    budget_tokens: total * 3,
    active_seconds_recorded: 30,
    wall_seconds: 40,
    wall_complete: true,
    human_wait_seconds: 0,
    human_wait_status: "recorded",
    human_wait_intervals: [],
    instrumentation: "physical_requests",
    coverage: "complete",
    recorded_attempts: total,
    reported_attempts: total,
    unknown_usage_attempts: 0,
    reported_input_tokens: total * 2,
    reported_output_tokens: total,
    reported_total_tokens: total * 3,
    fixed_limits: { max_tokens: 1000000000, max_model_calls: 10000 },
    notice,
    attempts_total: total,
    attempts_offset: offset,
    attempts_limit: limit,
    attempts: Array.from(
      { length: Math.max(0, Math.min(limit, total - offset)) },
      (_, index) => ({
        call_index: offset + index + 1,
        reserved_tokens: 128000,
        reported_input_tokens: 2,
        reported_output_tokens: 1,
        reported_total_tokens: 3,
        settled: true,
        outcome: "SUCCEEDED" as const,
        started_at: "2026-10-29T10:00:00Z",
        finished_at: "2026-10-29T10:00:01Z",
      }),
    ),
  };
}

function requestedPage(url: string): UsagePageOptions {
  const parsed = new URL(url, "http://localhost");
  return {
    runId: decodeURIComponent(parsed.pathname.split("/")[4] ?? ""),
    offset: Number(parsed.searchParams.get("offset")),
    limit: Number(parsed.searchParams.get("limit")),
  };
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
beforeEach(() => {
  access.allowed = true;
  access.userId = "user";
});

it("101次请求可翻到第5页第101次，各页摘要和固定预算仍覆盖整次运行", async () => {
  const paths: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      paths.push(url);
      return Response.json(usagePage(requestedPage(url)));
    }),
  );
  render(<AgentUsage runId="run" />);
  await screen.findByText("第 1 次请求");
  expect(
    within(screen.getByRole("list", { name: "物理请求用量" })).getAllByRole(
      "listitem",
    ),
  ).toHaveLength(25);
  for (const firstIndex of [26, 51, 76, 101]) {
    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    await screen.findByText(`第 ${firstIndex} 次请求`);
    expect(
      screen.getByText("已报告总 token").nextElementSibling,
    ).toHaveTextContent("303");
    expect(
      screen.getByText("模型请求预留次数").nextElementSibling,
    ).toHaveTextContent("101");
  }
  expect(paths).toEqual(
    [0, 25, 50, 75, 100].map(
      (offset) =>
        `/admin/platform/agent-runs/run/usage?offset=${offset}&limit=25`,
    ),
  );
  expect(
    screen.getByRole("navigation", { name: "列表分页" }),
  ).toHaveTextContent("共 101 条 第 5 页");
  expect(screen.getByRole("button", { name: "下一页" })).toBeDisabled();
  expect(screen.queryByText("第 1 次请求")).not.toBeInTheDocument();
  expect(screen.getByText(/汇总与固定预算涵盖整次运行/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "查看运行固定预算" }));
  expect(screen.getByText("1000000000")).toBeInTheDocument();
  expect(screen.getByText("查看本页观测原始数据")).toBeInTheDocument();
});

it("切换页容量归首页并发送真实limit，100条容量仍可读取第101条", async () => {
  const paths: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      paths.push(url);
      return Response.json(usagePage(requestedPage(url)));
    }),
  );
  render(<AgentUsage runId="run" />);
  await screen.findByText("第 1 次请求");
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await screen.findByText("第 26 次请求");
  await chooseSelect("每页条数", "100 条/页");
  await screen.findByText("第 100 次请求");
  expect(paths.at(-1)).toBe(
    "/admin/platform/agent-runs/run/usage?offset=0&limit=100",
  );
  expect(
    screen.getByRole("navigation", { name: "列表分页" }),
  ).toHaveTextContent("第 1 页");
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await screen.findByText("第 101 次请求");
  expect(paths.at(-1)).toBe(
    "/admin/platform/agent-runs/run/usage?offset=100&limit=100",
  );
  expect(
    screen.getByText("已报告总 token").nextElementSibling,
  ).toHaveTextContent("303");
});

it("非零总量的页外空页不冒充空账本，仍保留返回入口", async () => {
  let count = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      count++;
      return Response.json(
        usagePage({ ...requestedPage(url), total: count === 1 ? 101 : 20 }),
      );
    }),
  );
  render(<AgentUsage runId="run" />);
  await screen.findByText("第 1 次请求");
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await screen.findByText("本页暂无请求记录，请返回上一页查看。");
  expect(
    screen.queryByText("暂无请求账本，不能据此认定未调用模型。"),
  ).not.toBeInTheDocument();
  expect(
    screen.getByRole("navigation", { name: "列表分页" }),
  ).toHaveTextContent("共 20 条 第 2 页");
  expect(screen.getByRole("button", { name: "上一页" })).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: "上一页" }));
  await screen.findByText("第 1 次请求");
});

it("总量为零显示共0条，但不把缺账本解释为没有调用模型", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      Response.json(usagePage({ ...requestedPage(url), total: 0 })),
    ),
  );
  render(<AgentUsage runId="empty" />);
  await screen.findByText("暂无请求账本，不能据此认定未调用模型。");
  expect(
    screen.getByRole("navigation", { name: "列表分页" }),
  ).toHaveTextContent("共 0 条 第 1 页");
  expect(screen.getByRole("button", { name: "上一页" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "下一页" })).toBeDisabled();
});

it.each(["run", "identity", "permission", "unmount"] as const)(
  "切页请求中%s变化会取消请求，迟到页不能覆盖当前上下文",
  async (change) => {
    let finish: ((response: Response) => void) | undefined;
    let pendingSignal: AbortSignal | undefined;
    const paths: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, options?: RequestInit) => {
        paths.push(url);
        if (paths.length === 2) {
          pendingSignal = options?.signal ?? undefined;
          return new Promise<Response>((resolve) => {
            finish = resolve;
          });
        }
        return Promise.resolve(
          Response.json(
            usagePage({
              ...requestedPage(url),
              notice: paths.length === 1 ? "原始上下文" : "新的上下文",
            }),
          ),
        );
      }),
    );
    const view = render(<AgentUsage runId="run" />);
    await screen.findByText("第 1 次请求");
    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    await waitFor(() => expect(paths).toHaveLength(2));
    if (change === "identity") access.userId = "other";
    if (change === "permission") access.allowed = false;
    if (change === "unmount") view.unmount();
    else
      view.rerender(
        <AgentUsage runId={change === "run" ? "other-run" : "run"} />,
      );
    expect(pendingSignal?.aborted).toBe(true);
    if (change === "run" || change === "identity") {
      await screen.findByText("新的上下文");
      expect(paths.at(-1)).toBe(
        `/admin/platform/agent-runs/${change === "run" ? "other-run" : "run"}/usage?offset=0&limit=25`,
      );
    }
    if (change === "permission")
      await screen.findByText("当前身份无读取运行用量的权限。");
    await act(async () => {
      finish?.(Response.json(usagePage({ offset: 25, notice: "旧页迟到" })));
    });
    expect(screen.queryByText("旧页迟到")).not.toBeInTheDocument();
    if (change === "run" || change === "identity")
      expect(screen.queryByText("第 26 次请求")).not.toBeInTheDocument();
  },
);

it.each(["attempts_total", "attempts_offset", "attempts_limit"] as const)(
  "缺少%s不冒充完整账本",
  async (field) => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        const body: Partial<AgentUsageData> = usagePage();
        delete body[field];
        return Response.json(body);
      }),
    );
    render(<AgentUsage runId="run" />);
    await screen.findByText(/服务端响应与接口契约不一致/);
    expect(screen.queryByText("已报告总 token")).not.toBeInTheDocument();
  },
);

it.each(["attempts_offset", "attempts_limit"] as const)(
  "响应%s与所选分页不一致时拒绝显示其他页",
  async (field) => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Response.json({ ...usagePage(), [field]: 50 })),
    );
    render(<AgentUsage runId="run" />);
    await screen.findByText(/服务端响应与接口契约不一致/);
    expect(screen.queryByText("第 1 次请求")).not.toBeInTheDocument();
  },
);
