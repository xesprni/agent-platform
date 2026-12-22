/** 验证监控快照、未知读数、查看权限和单独初始化的请求顺序。 */
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { ComponentStatusPage } from "./ComponentStatusPage";
import type { SystemComponent } from "./api";

const permissions = new Set<string>();
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({ can: (permission: string) => permissions.has(permission) }),
}));

const missing: SystemComponent = {
  key: "agent_persistence",
  state: "needs_initialization",
  detail: "Agent 对话运行需要初始化持久化表。",
  missing_tables: ["checkpoints", "store"],
  can_initialize: true,
};
const ready: SystemComponent = {
  ...missing,
  state: "ready",
  detail: "对话存储可用。",
  missing_tables: [],
  can_initialize: false,
};
const firstCheck = "2026-11-19T04:21:51Z";
const nextCheck = "2026-11-19T04:22:06Z";
const statusUrl =
  "/admin/riskcenter/system/components?include_async_roles=true";
const queueReadings = [
  { name: "control", pending: 0 },
  { name: "rule", pending: 19 },
  { name: "agent", pending: 24 },
] as const;

function report(...components: SystemComponent[]) {
  return Response.json({ checked_at: firstCheck, components });
}

function snapshot(
  queues: ReadonlyArray<{
    name: "rule" | "agent" | "control";
    pending: number | null;
  }>,
  checkedAt = firstCheck,
) {
  return Response.json({
    checked_at: checkedAt,
    components: [{ ...ready, key: "database", latency_ms: 12 }, ready],
    queues,
  });
}

function queueRegion() {
  return within(screen.getByRole("region", { name: "队列积压" }));
}

afterEach(() => {
  cleanup();
  permissions.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

it("没有查看权限时访问深链不发出检查请求", () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  render(<ComponentStatusPage />);
  expect(screen.getByText(/当前账号没有此页面的权限/)).toBeVisible();
  expect(fetch).not.toHaveBeenCalled();
});

it("只读用户可以区分备用和未观测并看到缺表，无初始化入口", async () => {
  permissions.add("security.read");
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      report(
        { ...ready, key: "beat", state: "standby", detail: "由其他副本调度。" },
        {
          ...ready,
          key: "worker",
          state: "unobserved",
          detail: "Worker 独立部署。",
        },
        { ...missing, can_initialize: false },
      ),
    ),
  );
  render(<ComponentStatusPage />);
  expect(await screen.findByText("备用")).toBeVisible();
  expect(screen.getByText("未观测")).toBeVisible();
  expect(screen.getByText("checkpoints")).toBeVisible();
  const health = within(screen.getByRole("region", { name: "组件健康" }));
  for (const [label, expected] of [
    ["运行正常", "1"],
    ["待确认", "1"],
    ["待处理", "1"],
    ["故障", "0"],
  ]) {
    expect(health.getByText(label).nextElementSibling).toHaveTextContent(
      expected,
    );
  }
  expect(queueRegion().getAllByText("未知")).toHaveLength(4);
  expect(screen.queryByRole("button", { name: "初始化对话存储" })).toBeNull();
});

it("结构不一致时管理员也只能查看详情和重新检查", async () => {
  permissions.add("security.read");
  permissions.add("security.manage");
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      report({
        ...missing,
        state: "inconsistent",
        can_initialize: false,
        detail: "请核对数据库中的 SDK 迁移记录。",
      }),
    ),
  );
  render(<ComponentStatusPage />);
  expect(await screen.findByText("结构不一致")).toBeVisible();
  expect(screen.queryByRole("link", { name: "下载初始化 SQL" })).toBeNull();
  expect(screen.queryByRole("button", { name: "初始化对话存储" })).toBeNull();
  expect(screen.getByRole("button", { name: "重新检查" })).toBeEnabled();
});

it.each(["succeeded", "lost-receipt", "failed-refresh", "busy"] as const)(
  "管理员确认一次初始化并以 GET 核对结果：%s",
  async (outcome) => {
    permissions.add("security.read");
    permissions.add("security.manage");
    const fetch = vi.fn().mockResolvedValueOnce(report(missing));
    if (outcome === "lost-receipt") {
      fetch.mockResolvedValueOnce(new Response(null, { status: 503 }));
    } else if (outcome === "busy") {
      fetch.mockResolvedValueOnce(
        Response.json(
          {
            error: {
              code: "SDK_INITIALIZATION_BUSY",
              message: "另一实例正在初始化。",
            },
          },
          { status: 409 },
        ),
      );
    } else {
      fetch.mockResolvedValueOnce(Response.json(ready));
      if (outcome === "failed-refresh") {
        fetch.mockResolvedValueOnce(new Response(null, { status: 503 }));
      }
    }
    fetch.mockResolvedValueOnce(report(ready));
    vi.stubGlobal("fetch", fetch);
    const user = userEvent.setup();
    render(<ComponentStatusPage />);
    await user.click(
      await screen.findByRole("button", { name: "初始化对话存储" }),
    );
    const dialog = await screen.findByRole("alertdialog");
    expect(fetch).toHaveBeenCalledTimes(1);
    await user.click(
      within(dialog).getByRole("button", { name: "确认初始化" }),
    );
    if (outcome !== "succeeded") {
      await user.click(
        await screen.findByRole("button", { name: "重新检查状态" }),
      );
    }
    expect(await screen.findByText("对话存储可用。")).toBeVisible();
    expect(fetch.mock.calls.map(([path, init]) => [path, init.method])).toEqual(
      [
        [statusUrl, "GET"],
        [
          "/admin/riskcenter/system/components/agent-persistence/initialize",
          "POST",
        ],
        ...(outcome === "failed-refresh" ? [[statusUrl, "GET"]] : []),
        [statusUrl, "GET"],
      ],
    );
    expect(screen.queryByRole("button", { name: "初始化对话存储" })).toBeNull();
  },
);

it.each([missing, ready])(
  "可下载供 DBA 手动执行的初始化 SQL：$state",
  async (component) => {
    permissions.add("security.read");
    const fetch = vi.fn().mockResolvedValueOnce(report(component));
    vi.stubGlobal("fetch", fetch);
    render(<ComponentStatusPage />);
    const link = await screen.findByRole("link", { name: "下载初始化 SQL" });
    expect(link).toHaveAttribute(
      "download",
      "initialize_agent_persistence.sql",
    );
    expect(link.getAttribute("href")).toContain("initialize_agent_persistence");
    expect(fetch).toHaveBeenCalledTimes(1);
  },
);

it("显示三个队列的合计、各自的读数和成功检查的耗时", async () => {
  permissions.add("security.read");
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValueOnce(snapshot(queueReadings)),
  );
  render(<ComponentStatusPage />);
  await screen.findByRole("region", { name: "队列积压" });
  expect(queueRegion().getByText("43")).toBeVisible();
  for (const { name, pending } of queueReadings) {
    const item = queueRegion().getByText(name).closest("li");
    expect(item).toHaveTextContent(new RegExp(String(pending)));
  }
  expect(screen.getByText(/12\s*ms/)).toBeVisible();
});

it.each(["unavailable", "missing"] as const)(
  "单个队列读数不可得时仍显示其他读数，合计为未知：%s",
  async (cause) => {
    permissions.add("security.read");
    const queues =
      cause === "missing"
        ? queueReadings.filter((queue) => queue.name !== "agent")
        : queueReadings.map((queue) =>
            queue.name === "agent" ? { ...queue, pending: null } : queue,
          );
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(snapshot(queues)));
    render(<ComponentStatusPage />);
    await screen.findByRole("region", { name: "队列积压" });
    expect(queueRegion().getAllByText("未知").length).toBeGreaterThanOrEqual(2);
    expect(queueRegion().getByText("19")).toBeVisible();
    expect(queueRegion().getByText("0")).toBeVisible();
  },
);

it("刷新失败保留上次快照，重新检查成功后更新待领取数和检查时间", async () => {
  permissions.add("security.read");
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(snapshot(queueReadings))
    .mockResolvedValueOnce(new Response(null, { status: 503 }))
    .mockResolvedValueOnce(
      snapshot(
        queueReadings.map((queue) => ({ ...queue, pending: 0 })),
        nextCheck,
      ),
    );
  vi.stubGlobal("fetch", fetch);
  const user = userEvent.setup();
  render(<ComponentStatusPage />);
  await screen.findByRole("region", { name: "队列积压" });
  await user.click(screen.getByRole("button", { name: "重新检查" }));
  expect(await screen.findByText(/当前显示上次成功检查的结果/)).toBeVisible();
  expect(queueRegion().getByText("43")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "重新检查" }));
  expect(await queueRegion().findAllByText("0")).toHaveLength(4);
  expect(screen.queryByText(/当前显示上次成功检查的结果/)).toBeNull();
  expect(queueRegion().queryByText("43")).toBeNull();
  expect(
    screen.getByText((text) =>
      text.includes(new Date(nextCheck).toLocaleString()),
    ),
  ).toBeVisible();
  expect(fetch).toHaveBeenCalledTimes(3);
});

it("手动启用定时刷新后持续轮询，隐藏或关闭时停止", async () => {
  permissions.add("security.read");
  const fetch = vi.fn(async () => snapshot(queueReadings));
  vi.stubGlobal("fetch", fetch);
  render(<ComponentStatusPage />);
  const toggle = await screen.findByRole("checkbox", { name: /30\s*秒/ });
  expect(toggle).not.toBeChecked();
  vi.useFakeTimers();
  await act(() => vi.advanceTimersByTimeAsync(30_000));
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.click(toggle);
  await act(() => vi.advanceTimersByTimeAsync(30_000));
  expect(fetch).toHaveBeenCalledTimes(2);
  await act(() => vi.advanceTimersByTimeAsync(30_000));
  expect(fetch).toHaveBeenCalledTimes(3);
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
  fireEvent(document, new Event("visibilitychange"));
  await act(() => vi.advanceTimersByTimeAsync(60_000));
  expect(fetch).toHaveBeenCalledTimes(3);
  hidden.mockReturnValue(false);
  fireEvent(document, new Event("visibilitychange"));
  await act(() => vi.advanceTimersByTimeAsync(30_000));
  expect(fetch).toHaveBeenCalledTimes(4);
  fireEvent.click(toggle);
  await act(() => vi.advanceTimersByTimeAsync(60_000));
  expect(fetch).toHaveBeenCalledTimes(4);
});

it("打开初始化确认框时暂停监控轮询，等待管理员处理", async () => {
  permissions.add("security.read");
  permissions.add("security.manage");
  const fetch = vi.fn(async () => report(missing));
  vi.stubGlobal("fetch", fetch);
  render(<ComponentStatusPage />);
  const initialize = await screen.findByRole("button", {
    name: "初始化对话存储",
  });
  vi.useFakeTimers();
  fireEvent.click(screen.getByRole("checkbox", { name: /30\s*秒/ }));
  fireEvent.click(initialize);
  expect(screen.getByRole("alertdialog")).toBeVisible();
  await act(() => vi.advanceTimersByTimeAsync(60_000));
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("单独启用 Kafka 接入时显示心跳故障，未启用的结果投递不计入故障", async () => {
  permissions.add("security.read");
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      report(
        { ...ready, key: "api" },
        {
          ...ready,
          key: "kafka_ingress",
          state: "unavailable",
          detail: "本副本进程心跳已过期。",
        },
      ),
    ),
  );
  render(<ComponentStatusPage />);
  const table = await screen.findByRole("table", { name: "组件监控明细" });
  const ingress = within(table).getByRole("row", { name: /Kafka 接入进程/ });
  expect(within(ingress).getByText("不可用")).toBeVisible();
  expect(within(ingress).getByText("本副本进程心跳已过期。")).toBeVisible();
  expect(within(table).queryByText("结果投递进程")).toBeNull();
  const health = within(screen.getByRole("region", { name: "组件健康" }));
  expect(health.getByText("故障").nextElementSibling).toHaveTextContent("1");
});

it("按八个组件展示监控读数，每行以同一顺序呈现状态、指标和检查说明", async () => {
  permissions.add("security.read");
  const keys: SystemComponent["key"][] = [
    "database",
    "agent_persistence",
    "worker",
    "api",
    "beat",
    "kafka_ingress",
    "result_delivery",
    "broker",
  ];
  const components = keys.map((key) => ({
    ...ready,
    key,
    detail: key + " 检查完成。",
  }));
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValueOnce(
      Response.json({
        checked_at: firstCheck,
        components,
        queues: queueReadings,
        metrics: {
          api: {
            uptime_seconds: 3650,
            completed_requests: 1800,
            server_errors: 0,
            mean_duration_ms: 12,
          },
          worker: {
            phase: "active",
            heartbeat_age_seconds: 3,
            worker: { active_tasks: 0, pool_slots: 8 },
          },
          beat: {
            phase: "standby",
            heartbeat_age_seconds: 1,
            beat: {
              tick_interval_seconds: 5,
              lease_seconds: 30,
              last_published_at: null,
            },
          },
          kafka_ingress: { phase: "active", heartbeat_age_seconds: 2 },
          result_delivery: { phase: "active", heartbeat_age_seconds: 0 },
          database: { checked_out: 3, idle: 0, capacity: 15 },
          broker: { used_memory_bytes: 1048576, connected_clients: 12 },
          agent_persistence: {
            present_tables: 6,
            required_tables: 6,
            checkpoint_readable: true,
            store_readable: false,
          },
        },
      }),
    ),
  );
  render(<ComponentStatusPage />);
  const table = await screen.findByRole("table", { name: "组件监控明细" });
  const headers = within(table).getAllByRole("columnheader");
  expect(headers.map((h) => h.textContent)).toEqual([
    "组件",
    "状态",
    "监控指标",
    "检查说明",
  ]);
  function reading(name: string, label: string, value: string) {
    const row = within(table).getByRole("rowheader", { name }).closest("tr");
    if (!row) throw new Error("未找到组件行");
    expect(row.cells).toHaveLength(4);
    expect(
      within(row.cells[2]).getByText(label).nextElementSibling,
    ).toHaveTextContent(value);
  }
  reading("API 服务", "服务端错误（5xx）", "0");
  reading("API 服务", "平均请求耗时", "12 ms");
  reading("Celery Worker", "执行中任务", "0");
  reading("Celery Worker", "并发槽位", "8");
  reading("Celery Beat", "租约时长", "30 秒");
  reading("Celery Beat", "最近成功投递", "未采集");
  reading("Kafka 接入进程", "距上次心跳", "2 秒");
  reading("结果投递进程", "距上次心跳", "0 秒");
  reading("MySQL 数据库", "池内空闲连接", "0");
  reading("任务队列", "入口节点内存", "1 MiB");
  reading("Agent 对话存储", "已建表 / 所需表", "6 / 6");
  reading("Agent 对话存储", "Checkpoint 读取", "成功");
  reading("Agent 对话存储", "Store 读取", "失败");
  for (const label of [
    "HTTP 响应分布，共 1,800 次，5xx 0，其他响应 1,800",
    "执行槽位占用，共 8 个槽位，执行中 0，空闲 8",
    "连接池分配，共 15 个连接，已借出 3，空闲 0，可新建 12",
    "所需表覆盖，共 6 张表，已识别 6，缺少 0",
  ]) {
    expect(within(table).getByRole("img", { name: label })).toBeVisible();
  }
});

it("旧 API 快照仍保留即时探测耗时，缺少的监控值显示未采集", async () => {
  permissions.add("security.read");
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValueOnce(
        report({ ...ready, key: "database", latency_ms: 0 }),
      ),
  );
  render(<ComponentStatusPage />);
  const table = await screen.findByRole("table", { name: "组件监控明细" });
  expect(
    within(table).getByText("查询探测耗时").nextElementSibling,
  ).toHaveTextContent("0 ms");
  expect(
    within(table).getByText("已借出连接").nextElementSibling,
  ).toHaveTextContent("未采集");
});
