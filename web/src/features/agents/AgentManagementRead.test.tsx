import { chooseSelect, findSelectOption } from "../../test-support/select";
/** 有界差异、本人历史和用量的可观察契约；不从缺失信息推测实际消耗。 */
import { afterEach, expect, it, vi } from "vitest";
import { cleanup,
  fireEvent,
  screen,
  waitFor } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import {
  createMemoryRouter,
  RouterProvider,
  MemoryRouter,
} from "react-router-dom";
import { AgentVersionDiff } from "./AgentVersionDiff";
import { AgentRunHistory } from "./AgentRunHistory";
import { AgentUsage } from "./AgentUsage";
import { AgentsPage } from "./AgentsPage";
import { defaultConfig } from "./types";
import type { AgentUsageData } from "./managementContracts";

const access = vi.hoisted(() => ({ allowed: true, userId: "user" }));
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    can: () => access.allowed,
    user: { id: access.userId, tenant_id: "tenant" },
  }),
}));
const summary = {
  model_reservations: 2,
  tool_reservations: 1,
  budget_tokens: 900,
  active_seconds_recorded: 4,
  wall_seconds: 100,
  wall_complete: true,
  human_wait_seconds: null,
  human_wait_status: "unknown",
  instrumentation: "physical_requests",
  coverage: "complete",
  recorded_attempts: 2,
  reported_attempts: 0,
  unknown_usage_attempts: 2,
  reported_input_tokens: null,
  reported_output_tokens: null,
  reported_total_tokens: null,
} as const;
function usage(runId = "run"): AgentUsageData {
  return {
    ...summary,
    run_id: runId,
    fixed_limits: { max_tokens: 2000 },
    notice: "服务端真实观测",
    attempts_total: 2,
    attempts_offset: 0,
    attempts_limit: 25,
    attempts: Array.from({ length: 2 }, (_, index) => ({
      call_index: index + 1,
      reserved_tokens: 450,
      reported_input_tokens: null,
      reported_output_tokens: null,
      reported_total_tokens: null,
      settled: false,
      outcome: "RESERVED" as const,
      started_at: "2026-10-26T10:00:00Z",
      finished_at: null,
    })),
    human_wait_intervals: [],
  };
}
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  access.allowed = true;
  access.userId = "user";
});

it("版本差异保留比较方向、数组索引、缺失与null及裁剪提示", async () => {
  const paths: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      paths.push(url);
      if (url.includes("/versions?"))
        return Response.json({
          items: [
            { revision: 3, digest: "a".repeat(64), published: true },
            { revision: 2, digest: "b".repeat(64), published: true },
          ],
          total: 120,
        });
      const reverse = url.includes("from_revision=3");
      return Response.json({
        profile_id: "p",
        from_revision: reverse ? 3 : 2,
        to_revision: reverse ? 2 : 3,
        from_digest: "from",
        to_digest: "to",
        scope: "config_and_dependency_bindings",
        notice: "仅配置与固定依赖",
        truncated: true,
        changes: [
          {
            path: "/config/tools/0",
            operation: "add",
            before: {
              exists: false,
              value: null,
              truncated: false,
              digest: null,
            },
            after: {
              exists: true,
              value: null,
              truncated: false,
              digest: "leaf-digest",
            },
          },
          {
            path: "/config/large_text",
            operation: "add",
            before: {
              exists: false,
              value: null,
              truncated: false,
              digest: null,
            },
            after: {
              exists: true,
              value: null,
              truncated: true,
              digest: "large-digest",
            },
          },
        ],
      });
    }),
  );
  render(<AgentVersionDiff profileId="p" />);
  await findSelectOption("比较起点修订", "r3 · 曾发布");
  fireEvent.keyDown(screen.getByLabelText("比较起点修订"), { key: "Escape" });
  await findSelectOption("比较终点修订", "r3 · 曾发布");
  await chooseSelect(screen.getByLabelText("比较起点修订"), /^r2(?: ·|（|$)/);
  await chooseSelect(screen.getByLabelText("比较终点修订"), /^r3(?: ·|（|$)/);
  fireEvent.click(screen.getByRole("button", { name: "比较所选修订" }));
  await screen.findByText("r2 → r3");
  expect(screen.getAllByText("不存在")).toHaveLength(2);
  expect(screen.getAllByText("null（存在）")).toHaveLength(1);
  expect(screen.getByText("/config/tools/0")).toBeInTheDocument();
  expect(screen.getByText(/未显示的内容不能视为相同/)).toBeInTheDocument();
  expect(screen.getByText(/值已裁剪/)).toBeInTheDocument();
  await chooseSelect(screen.getByLabelText("比较起点修订"), /^r3(?: ·|（|$)/);
  await chooseSelect(screen.getByLabelText("比较终点修订"), /^r2(?: ·|（|$)/);
  expect(screen.queryByText("r2 → r3")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "比较所选修订" }));
  await screen.findByText("r3 → r2");
  expect(paths).toContain("/admin/platform/agents/p/diff?from_revision=2&to_revision=3");
  expect(paths).toContain("/admin/platform/agents/p/diff?from_revision=3&to_revision=2");
});

it("未知用量不是零，墙钟减活动不被显示成人工等待", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => Response.json(usage())),
  );
  render(<AgentUsage runId="run" />);
  await screen.findByText("服务端真实观测");
  expect(
    screen.getByText("已报告总 token").nextElementSibling,
  ).toHaveTextContent("未知（未报告）");
  expect(
    screen.getByText("预算占用 token").nextElementSibling,
  ).toHaveTextContent("900");
  expect(screen.getByText("人工等待时间").nextElementSibling).toHaveTextContent(
    "未知",
  );
  expect(screen.queryByText("96 秒")).not.toBeInTheDocument();
  expect(screen.getByText(/预留次数不证明请求已发送/)).toBeInTheDocument();
  expect(screen.getByText("查看本页观测原始数据")).toBeInTheDocument();
});

it("人工等待只展示明确审计时长，并可查看原始区间", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({
        ...usage(),
        human_wait_status: "recorded",
        human_wait_seconds: 7,
        human_wait_intervals: [
          {
            attempt: 1,
            started_at: "2026-10-26T10:00:00Z",
            finished_at: "2026-10-26T10:00:07Z",
            seconds: 7,
            source: "pause_resume_audit",
          },
        ],
      }),
    ),
  );
  render(<AgentUsage runId="run" />);
  await screen.findByText("服务端真实观测");
  expect(screen.getByText("人工等待时间").nextElementSibling).toHaveTextContent(
    "7 秒（成对暂停 / 恢复审计）",
  );
  expect(screen.getByText("查看暂停与恢复区间")).toBeInTheDocument();
});

it("本人运行历史真实分页和固定修订筛选，用量仅按需读取", async () => {
  const paths: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      paths.push(url);
      if (url.includes("/usage")) return Response.json(usage("run-selected"));
      return Response.json({
        total: 150,
        items: [
          {
            run_id: "run-selected",
            thread_id: "thread",
            profile_revision: 7,
            status: "FAILED",
            created_at: "2026-10-26T10:00:00Z",
            completed_at: null,
            writer_stopped: true,
            usage: summary,
          },
        ],
      });
    }),
  );
  render(
    <MemoryRouter
      initialEntries={["/agents/p?view=runs&returnTo=%2Fagents%3Fpage%3D3"]}
    >
      <AgentRunHistory profileId="p" />
    </MemoryRouter>,
  );
  await screen.findByText("run-selected");
  expect(paths).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await waitFor(() =>
    expect(paths).toContain("/admin/platform/agents/p/runs?offset=25&limit=25"),
  );
  await chooseSelect(screen.getByLabelText("运行状态"), "失败");
  fireEvent.change(screen.getByLabelText("固定配置修订"), {
    target: { value: "7" },
  });
  fireEvent.click(screen.getByRole("button", { name: "应用筛选" }));
  await waitFor(() =>
    expect(paths).toContain(
      "/admin/platform/agents/p/runs?offset=0&limit=25&status=FAILED&profile_revision=7",
    ),
  );
  const usageTrigger = screen.getByRole("button", { name: "查看用量" });
  usageTrigger.focus();
  fireEvent.click(usageTrigger);
  await screen.findByText("服务端真实观测");
  expect(paths).toContain(
    "/admin/platform/agent-runs/run-selected/usage?offset=0&limit=25",
  );
  expect(
    screen.getByRole("dialog", { name: "所选运行用量" }),
  ).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "查看运行与产物" })).toHaveAttribute(
    "href",
    "/runs/run-selected?returnTo=%2Fagents%2Fp%3Fview%3Druns%26returnTo%3D%252Fagents%253Fpage%253D3",
  );
  fireEvent.click(screen.getByRole("button", { name: "关闭侧栏" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "查看用量" })).toHaveFocus();
  expect(paths.filter((path) => path.includes("/usage"))).toHaveLength(1);
});

it("权限撤销取消读取并隐藏迟到用量", async () => {
  let finish: ((response: Response) => void) | undefined;
  let signal: AbortSignal | undefined;
  vi.stubGlobal(
    "fetch",
    vi.fn((_url: string, options?: RequestInit) => {
      signal = options?.signal ?? undefined;
      return new Promise<Response>((resolve) => {
        finish = resolve;
      });
    }),
  );
  const view = render(<AgentUsage runId="run" />);
  access.allowed = false;
  view.rerender(<AgentUsage runId="run" />);
  expect(signal?.aborted).toBe(true);
  finish?.(Response.json(usage()));
  await screen.findByText("当前身份无读取运行用量的权限。");
  expect(screen.queryByText("服务端真实观测")).not.toBeInTheDocument();
});

it("相同权限但身份切换时，旧请求不能覆盖新身份用量", async () => {
  let finish: ((response: Response) => void) | undefined;
  let calls = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(() => {
      calls++;
      return calls === 1
        ? new Promise<Response>((resolve) => {
            finish = resolve;
          })
        : Promise.resolve(Response.json({ ...usage(), notice: "新身份观测" }));
    }),
  );
  const view = render(<AgentUsage runId="run" />);
  access.userId = "other";
  view.rerender(<AgentUsage runId="run" />);
  await screen.findByText("新身份观测");
  finish?.(Response.json(usage()));
  await waitFor(() =>
    expect(screen.queryByText("服务端真实观测")).not.toBeInTheDocument(),
  );
  expect(calls).toBe(2);
});

it("历史错误可重试，成功空页明确提示可调整筛选", async () => {
  let calls = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => {
      calls++;
      return calls === 1
        ? Response.json(
            { error: { code: "UNAVAILABLE", message: "暂时无法读取历史" } },
            { status: 503 },
          )
        : Response.json({ items: [], total: 0 });
    }),
  );
  render(
    <MemoryRouter>
      <AgentRunHistory profileId="p" />
    </MemoryRouter>,
  );
  await screen.findByText(/暂时无法读取历史/);
  fireEvent.click(screen.getByRole("button", { name: "重试" }));
  await screen.findByText("当前筛选下没有本人的运行，可调整状态或固定修订。");
  expect(calls).toBe(2);
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("列表详情链接与管理按钮相互独立，不嵌套可交互控件", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({
        items: [
          {
            id: "p",
            name: "可审计配置",
            execution_available: true,
            config: defaultConfig(),
            revision: 2,
            active_revision: 1,
            enabled: false,
            visibility: "private",
          },
        ],
        total: 1,
      }),
    ),
  );
  const view = render(
    <RouterProvider
      router={createMemoryRouter(
        [{ path: "/agents", element: <AgentsPage /> }],
        { initialEntries: ["/agents"] },
      )}
    />,
  );
  const details = await screen.findByRole("link", { name: "可审计配置" });
  expect(details).toHaveAttribute("href", "/agents/p?returnTo=%2Fagents");
  expect(view.container.querySelector("a button")).toBeNull();
  expect(
    screen.queryByRole("button", { name: "更多操作" }),
  ).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "复制" })).toBeInTheDocument();
  expect(
    screen.getByRole("switch", { name: "可审计配置启用状态" }),
  ).not.toBeChecked();
  expect(screen.getByText("仅拥有者")).toBeInTheDocument();
});

it("用量契约错误显示失败与重试，不把错误响应显示成零消耗", async () => {
  let calls = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => {
      calls++;
      return Response.json(calls === 1 ? { run_id: "run" } : usage());
    }),
  );
  render(<AgentUsage runId="run" />);
  await screen.findByText(/服务端响应与接口契约不一致/);
  expect(screen.queryByText("预算占用 token")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "重试" }));
  await screen.findByText("服务端真实观测");
  expect(calls).toBe(2);
});

it("完整审计确认没有人工等待时展示零等待，不声称存在配对区间", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({
        ...usage(),
        human_wait_status: "recorded",
        human_wait_seconds: 0,
        human_wait_intervals: [],
      }),
    ),
  );
  render(<AgentUsage runId="run" />);
  await screen.findByText("服务端真实观测");
  expect(screen.getByText("人工等待时间").nextElementSibling).toHaveTextContent(
    "未记录人工等待（0 秒）",
  );
  expect(screen.getByText("本次无等待区间。")).toBeInTheDocument();
  expect(screen.queryByText("查看暂停与恢复区间")).not.toBeInTheDocument();
});
