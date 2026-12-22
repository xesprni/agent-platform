import { chooseSelect, findSelectOption } from "../../test-support/select";
/** 目录与二级任务的真实路由交互；计划专用执行、幂等与迟到完成不改变新对象。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { SchedulesPage } from "./SchedulesPage";
import {
  ScheduleCreatePage,
  ScheduleDetailPage,
  ScheduleEditPage,
} from "./SchedulePages";
import type { Schedule } from "./types";
const permissions = vi.hoisted(() => ({
  values: ["read", "edit", "execute", "data.read"],
}));
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "user", tenant_id: "tenant" },
    can: (value: string) => permissions.values.includes(value),
  }),
}));
const schedule: Schedule = {
  id: "schedule",
  name: "窗口检查",
  revision: 2,
  enabled: true,
  target_kind: "RULE_EVALUATION",
  schedule_type: "interval",
  interval_seconds: 60,
  timezone: "UTC",
  parameters: { policy_id: "policy", business_id: "scheduled-order-001" },
  timeout_seconds: 120,
  max_attempts: 3,
  version_mode: "active",
};
let writes: { path: string; body: Record<string, unknown> }[];
let failTrigger = false;
let failRead = false;
let saveWait: Promise<void> | undefined;
beforeEach(() => {
  writes = [];
  failTrigger = false;
  failRead = false;
  saveWait = undefined;
  permissions.values = ["read", "edit", "execute", "data.read"];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      const path = String(input).replace("/admin/riskcenter", "");
      if (options?.method === "POST" || options?.method === "PATCH") {
        const body = JSON.parse(String(options.body ?? "{}"));
        writes.push({ path, body });
        if (path.endsWith("/trigger")) {
          if (failTrigger) throw new TypeError("网络连接中断");
          return Response.json({ trigger_id: "trigger", status: "PENDING" });
        }
        await saveWait;
        return Response.json({ ...schedule, ...body, revision: 3 });
      }
      if (path.startsWith("/policies?"))
        return Response.json({
          items: [{ id: "policy", name: "风控策略", active_version: 1 }],
          total: 1,
        });
      if (path.startsWith("/schedules?")) {
        if (failRead && writes.length) throw new TypeError("目录读取失败");
        return Response.json({ items: [schedule], total: 80 });
      }
      if (path.endsWith("/triggers?offset=0&limit=25"))
        return Response.json({ items: [], total: 0 });
      if (path === "/schedules/schedule" || path === "/schedules/other") {
        if (failRead && writes.length) throw new TypeError("详情读取失败");
        return Response.json({
          ...schedule,
          id: path.endsWith("other") ? "other" : "schedule",
          name: path.endsWith("other") ? "另一个计划" : schedule.name,
        });
      }
      throw new Error(`未声明请求 ${path}`);
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
function mount(path: string | string[] = "/schedules") {
  const router = createMemoryRouter(
    [
      { path: "/schedules", element: <SchedulesPage /> },
      { path: "/schedules/new", element: <ScheduleCreatePage /> },
      { path: "/schedules/:id", element: <ScheduleDetailPage /> },
      { path: "/schedules/:id/edit", element: <ScheduleEditPage /> },
    ],
    { initialEntries: typeof path === "string" ? [path] : path },
  );
  render(<RouterProvider router={router} />);
  return router;
}
it("目录的下次执行按计划时区跨日显示，详情仍保留微秒原文", async () => {
  const value = "2026-10-26T16:30:45.509769+00:00";
  const original = fetch;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      const path = String(input).replace("/admin/riskcenter", "");
      const item = { ...schedule, timezone: "Asia/Tokyo", next_run_at: value };
      if (path.startsWith("/schedules?"))
        return Response.json({ items: [item], total: 1 });
      if (path === "/schedules/schedule") return Response.json(item);
      return original(input, options);
    }),
  );
  mount();
  const nextRun = await screen.findByText("2026-10-27 01:30:45");
  expect(nextRun.closest("td")).toHaveTextContent("Asia/Tokyo");
  expect(screen.queryByText(value)).not.toBeInTheDocument();
  expect(screen.getByRole("columnheader", { name: "执行频率" })).toBeVisible();
  expect(screen.getByRole("group", { name: "窗口检查的操作" })).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "更多" }));
  expect(screen.getByRole("menuitem", { name: "编辑计划" })).toBeVisible();
  expect(screen.getByRole("menuitem", { name: "运行历史" })).toBeVisible();
  fireEvent.keyDown(screen.getByRole("menu"), { key: "Escape" });
  fireEvent.click(screen.getByRole("link", { name: "窗口检查" }));
  expect(await screen.findByText(value)).toBeInTheDocument();
});

async function openTrigger() {
  fireEvent.click(await screen.findByRole("button", { name: /^更多(操作)?$/ }));
  fireEvent.click(screen.getByRole("menuitem", { name: "立即执行 / 补跑" }));
}
it("目录无常驻表单，创建与详情链接保留来源页码，历史按需读取", async () => {
  const router = mount("/schedules?page=3");
  await screen.findByText("窗口检查");
  expect(screen.queryByLabelText("名称")).not.toBeInTheDocument();
  expect(screen.queryByLabelText("执行 / 补跑原因")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("link", { name: "窗口检查" }));
  await screen.findByText("计划配置");
  expect(
    new URLSearchParams(router.state.location.search).get("returnTo"),
  ).toBe("/schedules?page=3");
  expect(
    vi
      .mocked(fetch)
      .mock.calls.some(([url]) => String(url).includes("/triggers")),
  ).toBe(false);
  fireEvent.click(screen.getByRole("tab", { name: "运行历史与分析产物" }));
  await waitFor(() =>
    expect(
      vi
        .mocked(fetch)
        .mock.calls.some(([url]) => String(url).includes("/triggers")),
    ).toBe(true),
  );
});
it("触发失败保留原因并复用键重试；成功后的再次提交只重读", async () => {
  failTrigger = true;
  mount();
  await openTrigger();
  fireEvent.change(screen.getByLabelText("执行 / 补跑原因"), {
    target: { value: "复核窗口" },
  });
  fireEvent.click(screen.getByRole("button", { name: "创建独立运行" }));
  await screen.findByRole("alert");
  expect(screen.getByLabelText("执行 / 补跑原因")).toHaveValue("复核窗口");
  failTrigger = false;
  failRead = true;
  fireEvent.click(screen.getByRole("button", { name: "创建独立运行" }));
  await screen.findByText(/操作已提交，但状态刷新失败/);
  expect(screen.getAllByText(/目录读取失败/)).toHaveLength(1);
  expect(writes[1].body.idempotency_key).toBe(writes[0].body.idempotency_key);
  failRead = false;
  fireEvent.click(screen.getByRole("button", { name: "重新读取执行状态" }));
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "重新读取执行状态" }),
    ).toBeEnabled(),
  );
  expect(writes).toHaveLength(2);
});
it("暂停Toggle需要确认，取消零写入，真实接口不虚构修订CAS", async () => {
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "停止 窗口检查" }));
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  expect(writes).toHaveLength(0);
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "停止 窗口检查" })).toBeEnabled(),
  );
  fireEvent.click(screen.getByRole("button", { name: "停止 窗口检查" }));
  fireEvent.click(await screen.findByRole("button", { name: "确认暂停" }));
  await waitFor(() =>
    expect(writes).toEqual([{ path: "/schedules/schedule/pause", body: {} }]),
  );
});
it.each(["/schedules", "/schedules/schedule"])(
  "%s 补跑参数在POP离页前保护，取消保稿且只有一个blocker",
  async (path) => {
    const router = mount(["/schedules/other", path]);
    await openTrigger();
    fireEvent.change(screen.getByLabelText("执行 / 补跑原因"), {
      target: { value: "尚未提交的补跑原因" },
    });
    await act(() => router.navigate(-1));
    await screen.findByRole("alertdialog", {
      name: "离开前放弃未保存的修改？",
    });
    expect(router.state.blockers.size).toBe(1);
    fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
    expect(screen.getByLabelText("执行 / 补跑原因")).toHaveValue(
      "尚未提交的补跑原因",
    );
    await act(() => router.navigate(-1));
    fireEvent.click(screen.getByRole("button", { name: "放弃修改并离开" }));
    await waitFor(() =>
      expect(router.state.location.pathname).toBe("/schedules/other"),
    );
    expect(router.state.historyAction).toBe("POP");
    expect(writes).toHaveLength(0);
  },
);
it("只读身份可查看对象历史，管理与执行入口隐藏，直接编辑URL有权限状态", async () => {
  permissions.values = ["read"];
  const router = mount();
  await screen.findByText("窗口检查");
  expect(screen.queryByRole("link", { name: "编辑" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "停止 窗口检查" })).toBeDisabled();
  expect(
    screen.queryByRole("button", { name: "立即执行 / 补跑" }),
  ).not.toBeInTheDocument();
  await act(async () => {
    await router.navigate("/schedules/schedule/edit");
  });
  await screen.findByText("当前身份无编辑此计划的权限。");
  expect(writes).toHaveLength(0);
});
it("创建失败保稿，API成功但重读失败后只读重试，成功定位保存对象", async () => {
  const router = mount("/schedules/new?returnTo=%2Fschedules%3Fpage%3D3");
  expect(screen.getAllByRole("heading", { name: "新建定时任务" })).toHaveLength(
    1,
  );
  for (const title of ["执行安排", "目标与输入", "运行限制"]) {
    fireEvent.click(screen.getByRole("tab", { name: title }));
    expect(
      screen.getByRole("heading", { name: title, level: 2 }),
    ).toBeVisible();
  }
  fireEvent.click(screen.getByRole("tab", { name: "执行安排" }));
  fireEvent.change(await screen.findByLabelText("名称"), {
    target: { value: "新计划" },
  });
  fireEvent.click(screen.getByRole("tab", { name: "目标与输入" }));
  await findSelectOption("关联 Workflow", /风控策略/);
  await chooseSelect(screen.getByLabelText("关联 Workflow"), "风控策略");
  fireEvent.change(screen.getByLabelText("业务 ID"), {
    target: { value: "new-scheduled-order-001" },
  });
  failRead = true;
  fireEvent.submit(screen.getByLabelText("名称").closest("form")!);
  await screen.findByText(/详情读取失败/);
  expect(writes).toHaveLength(1);
  expect(screen.getByLabelText("名称")).toHaveValue("新计划");
  failRead = false;
  fireEvent.click(screen.getByRole("button", { name: "重新读取已保存计划" }));
  await waitFor(() =>
    expect(router.state.location.pathname).toBe("/schedules/schedule"),
  );
  expect(writes).toHaveLength(1);
  expect(
    new URLSearchParams(router.state.location.search).get("returnTo"),
  ).toBe("/schedules?page=3");
});
it("未应用JSON退出保护保留原文，确认离开才回来源目录", async () => {
  const router = mount(
    "/schedules/schedule/edit?returnTo=%2Fschedules%3Fpage%3D2",
  );
  await screen.findByLabelText("名称");
  fireEvent.click(screen.getByRole("tab", { name: "目标与输入" }));
  fireEvent.click(screen.getByText("高级目标参数"));
  fireEvent.change(screen.getByLabelText("完整目标参数 JSON"), {
    target: { value: "{invalid" },
  });
  const json = screen.getByLabelText("完整目标参数 JSON");
  fireEvent.click(screen.getByRole("tab", { name: "运行限制" }));
  expect(json).not.toBeVisible();
  fireEvent.click(screen.getByRole("tab", { name: "目标与输入" }));
  expect(screen.getByLabelText("完整目标参数 JSON")).toBe(json);
  expect(json).toHaveValue("{invalid");
  fireEvent.click(screen.getByRole("button", { name: "高级目标参数" }));
  expect(json).not.toBeVisible();
  expect(json).toHaveValue("{invalid");
  fireEvent.click(screen.getByRole("button", { name: "高级目标参数" }));
  expect(screen.getByLabelText("完整目标参数 JSON")).toBe(json);
  expect(json).toBeVisible();
  fireEvent.click(screen.getByRole("link", { name: "返回" }));
  await screen.findByRole("alertdialog", { name: "离开前放弃未保存的修改？" });
  fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(screen.getByLabelText("完整目标参数 JSON")).toHaveValue("{invalid");
  fireEvent.click(screen.getByRole("link", { name: "返回" }));
  fireEvent.click(
    await screen.findByRole("button", { name: "放弃修改并离开" }),
  );
  await waitFor(() =>
    expect(router.state.location.pathname + router.state.location.search).toBe(
      "/schedules?page=2",
    ),
  );
  expect(writes).toHaveLength(0);
});
it("旧编辑保存迟到完成不会抢回随后打开的新对象", async () => {
  let release: (() => void) | undefined;
  saveWait = new Promise<void>((resolve) => {
    release = resolve;
  });
  const router = mount("/schedules/schedule/edit");
  fireEvent.change(await screen.findByLabelText("名称"), {
    target: { value: "旧对象改名" },
  });
  fireEvent.submit(screen.getByLabelText("名称").closest("form")!);
  await waitFor(() => expect(writes).toHaveLength(1));
  await act(async () => {
    await router.navigate("/schedules/other/edit");
  });
  fireEvent.click(
    await screen.findByRole("button", { name: "放弃修改并离开" }),
  );
  await screen.findByDisplayValue("另一个计划");
  await act(async () => {
    release?.();
  });
  expect(router.state.location.pathname).toBe("/schedules/other/edit");
  expect(screen.getByLabelText("名称")).toHaveValue("另一个计划");
});

it.each(["2026-02-30 09:30", "0000-01-01 09:30", "2100-02-29 09:30"])(
  "补跑文本时间拒绝无效日期 %s 和倒置窗口，合法输入按浏览器本地时间转UTC",
  async (invalidDate) => {
    mount();
    await openTrigger();
    const start = screen.getByLabelText("窗口起点（可选，本地时间）");
    const end = screen.getByLabelText("窗口终点（可选，本地时间）");
    expect(start).toHaveAttribute("type", "text");
    fireEvent.change(screen.getByLabelText("执行 / 补跑原因"), {
      target: { value: "核查时间窗口" },
    });
    fireEvent.change(start, { target: { value: invalidDate } });
    fireEvent.click(screen.getByRole("button", { name: "创建独立运行" }));
    await screen.findByText(/窗口起点不是有效的本地日期时间/);
    expect(writes).toHaveLength(0);
    expect(start).toHaveValue(invalidDate);
    fireEvent.change(start, { target: { value: "2026-10-26 09:30" } });
    fireEvent.change(end, { target: { value: "2026-10-26 08:30" } });
    fireEvent.click(screen.getByRole("button", { name: "创建独立运行" }));
    await screen.findByText("窗口终点必须晚于窗口起点。");
    expect(writes).toHaveLength(0);
    fireEvent.change(end, { target: { value: "2026-10-26 10:30:15" } });
    fireEvent.click(screen.getByRole("button", { name: "创建独立运行" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0].body).toMatchObject({
      window_start: new Date("2026-10-26T09:30:00").toISOString(),
      window_end: new Date("2026-10-26T10:30:15").toISOString(),
    });
  },
);

it("计划Toggle未知结果不乐观翻转，同次确认禁止重发且保留核验说明", async () => {
  const original = fetch;
  let pauseWrites = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      if (String(input).endsWith("/pause")) {
        pauseWrites++;
        throw new TypeError("网络中断");
      }
      return original(input, options);
    }),
  );
  mount();
  const toggle = await screen.findByRole("button", {
    name: "停止 窗口检查",
  });
  fireEvent.click(toggle);
  expect(toggle).toHaveTextContent("停止");
  fireEvent.click(screen.getByRole("button", { name: "确认暂停" }));
  await screen.findByText(/启停结果未知，请关闭并刷新计划核对/);
  fireEvent.click(screen.getByRole("button", { name: "确认暂停" }));
  await screen.findByText(/上次启停结果未知，本次不会重发/);
  expect(pauseWrites).toBe(1);
  expect(toggle).toHaveTextContent("停止");
});
