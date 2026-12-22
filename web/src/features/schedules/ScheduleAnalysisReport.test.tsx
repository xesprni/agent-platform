/** 计划上下文切换、拒绝和迟到响应不能泄漏旧产物或模型输出。 */
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { ScheduleAnalysisReport } from "./ScheduleAnalysisReport";
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({ can: () => true }),
}));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
function report(triggerId = "trigger-a") {
  return {
    schedule_id: "schedule-a",
    trigger_id: triggerId,
    schedule_revision: 1,
    run_id: `run-${triggerId}`,
    status: "SUCCEEDED",
    result: null,
    error_code: null,
    drafts: [],
    drafts_truncated: false,
    artifacts: [],
    artifacts_truncated: false,
  };
}
function page(triggerId = "trigger-a") {
  return (
    <MemoryRouter>
      <ScheduleAnalysisReport scheduleId="schedule-a" triggerId={triggerId} />
    </MemoryRouter>
  );
}
it("拒绝错误计划触发身份，不呈现错误来源的产物", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => Response.json(report("wrong"))),
  );
  render(page());
  await screen.findByRole("button", { name: "重试" });
  expect(screen.queryByText(/run-wrong/)).not.toBeInTheDocument();
  expect(
    screen.queryByRole("heading", { name: "确定性报告" }),
  ).not.toBeInTheDocument();
});
it("刷新被拒绝后移除旧报告，不在权限错误下保留正文", async () => {
  const request = vi
    .fn()
    .mockResolvedValueOnce(Response.json(report()))
    .mockResolvedValueOnce(
      Response.json(
        { error: { code: "FORBIDDEN", message: "报告权限已收回" } },
        { status: 403 },
      ),
    );
  vi.stubGlobal("fetch", request);
  render(page());
  await screen.findByText(/run-trigger-a/);
  fireEvent.click(screen.getByRole("button", { name: "刷新报告" }));
  await screen.findByText(/报告权限已收回/);
  expect(screen.queryByText(/run-trigger-a/)).not.toBeInTheDocument();
});
it("切换触发取消旧请求，迟到响应不覆盖新触发", async () => {
  let finishOld: (value: Response) => void = () => {};
  let oldSignal: AbortSignal | undefined;
  const request = vi.fn((path: string, options: RequestInit) => {
    if (path.includes("trigger-a")) {
      oldSignal = options.signal ?? undefined;
      return new Promise<Response>((resolve) => {
        finishOld = resolve;
      });
    }
    return Promise.resolve(Response.json(report("trigger-b")));
  });
  vi.stubGlobal("fetch", request);
  const view = render(page());
  await waitFor(() => expect(request).toHaveBeenCalledTimes(1));
  view.rerender(page("trigger-b"));
  await screen.findByText(/run-trigger-b/);
  expect(oldSignal?.aborted).toBe(true);
  await act(async () => finishOld(Response.json(report())));
  expect(screen.queryByText(/run-trigger-a/)).not.toBeInTheDocument();
});
