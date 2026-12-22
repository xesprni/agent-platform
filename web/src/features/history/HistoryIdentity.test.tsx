/** 同权限切换身份也必须销毁旧报告查询，不能依赖权限布尔值发生变化。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { AgentRunReports } from "./AgentRunReports";
import { HistoryReportLoader } from "./HistoryReportLoader";
import { reportFixture } from "./reportFixture.test-support";
import { ScheduleAnalysisReport } from "../schedules/ScheduleAnalysisReport";

const auth = vi.hoisted(() => ({ id: "first" }));
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    can: () => true,
    user: { tenant_id: "tenant", id: auth.id },
  }),
}));
beforeEach(() => {
  auth.id = "first";
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it.each(["personal", "run", "schedule"])(
  "%s 报告在同权限身份变更时中止旧请求并重新授权读取",
  async (kind) => {
    const signals: AbortSignal[] = [];
    const doc = reportFixture();
    const request = vi.fn(async (_path: string, options?: RequestInit) => {
      if (options?.signal) signals.push(options.signal);
      if (signals.length > 1) return new Promise<Response>(() => {});
      return Response.json(
        kind === "personal"
          ? doc
          : kind === "run"
            ? {
                items: [
                  {
                    id: doc.id,
                    report_digest: doc.report_digest,
                    created_at: doc.created_at,
                    policy_id: "policy-a",
                    sample_count: 1,
                    comparison_mode: "ORIGINAL_RECHECK",
                  },
                ],
                truncated: false,
                limit: 10,
              }
            : {
                schedule_id: "schedule",
                trigger_id: "trigger",
                schedule_revision: 1,
                run_id: "old-private-run",
                status: "SUCCEEDED",
                result: null,
                error_code: null,
                drafts: [],
                drafts_truncated: false,
              },
      );
    });
    vi.stubGlobal("fetch", request);
    const content = (
      <MemoryRouter>
        {kind === "personal" ? (
          <HistoryReportLoader reportId="report-a" />
        ) : kind === "run" ? (
          <AgentRunReports runId="run" />
        ) : (
          <ScheduleAnalysisReport scheduleId="schedule" triggerId="trigger" />
        )}
      </MemoryRouter>
    );
    const view = render(content);
    if (kind === "run")
      fireEvent.click(screen.getByRole("button", { name: "查看本次分析报告" }));
    if (kind === "personal") await screen.findByRole("article");
    else if (kind === "run")
      await screen.findByRole("button", { name: "查看报告 report-a" });
    else await screen.findByText(/old-private-run/);
    auth.id = "second";
    view.rerender(
      <MemoryRouter>
        {kind === "personal" ? (
          <HistoryReportLoader reportId="report-a" />
        ) : kind === "run" ? (
          <AgentRunReports runId="run" />
        ) : (
          <ScheduleAnalysisReport scheduleId="schedule" triggerId="trigger" />
        )}
      </MemoryRouter>,
    );
    await waitFor(() => expect(request).toHaveBeenCalledTimes(2));
    expect(signals[0].aborted).toBe(true);
    expect(screen.queryByRole("article")).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "查看报告 report-a" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByText(/old-private-run/)).not.toBeInTheDocument();
  },
);

it("同权限换身份后旧正文迟到不能覆盖新身份结果", async () => {
  let finish: (response: Response) => void = () => {};
  const current = reportFixture();
  current.statistics.evidence[0].source_run_id = "current-source";
  const request = vi.fn(async () =>
    auth.id === "first"
      ? new Promise<Response>((resolve) => {
          finish = resolve;
        })
      : Response.json(current),
  );
  vi.stubGlobal("fetch", request);
  const view = render(
    <MemoryRouter>
      <HistoryReportLoader reportId="report-a" />
    </MemoryRouter>,
  );
  await waitFor(() => expect(request).toHaveBeenCalledTimes(1));
  auth.id = "second";
  view.rerender(
    <MemoryRouter>
      <HistoryReportLoader reportId="report-a" />
    </MemoryRouter>,
  );
  await screen.findByRole("article");
  fireEvent.click(screen.getByRole("tab", { name: "样本与证据" }));
  await screen.findByRole("link", { name: "current-source" });
  await act(async () => {
    finish(Response.json(reportFixture()));
  });
  expect(
    screen.queryByRole("link", { name: "source-1" }),
  ).not.toBeInTheDocument();
  expect(
    screen.getByRole("link", { name: "current-source" }),
  ).toBeInTheDocument();
});
