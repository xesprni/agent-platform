/** 证明用户看到明确分母/未知与固定引用，不把前端替身当真实回放验收。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  render as renderPublic,
  cleanup,
  fireEvent,
  screen,
  waitFor,
} from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import { MemoryRouter } from "react-router-dom";
import { AnalysisReportView } from "./AnalysisReportView";
import { AgentRunReports } from "./AgentRunReports";
import { HistoryReportLoader } from "./HistoryReportLoader";
import { ReportArtifacts } from "./ReportArtifacts";
import { reportFixture } from "./reportFixture.test-support";
import { historyReportSchema, ReportDisplay } from "./types";

const auth = vi.hoisted(() => ({ allowed: true }));
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({ can: () => auth.allowed }),
}));
beforeEach(() => {
  auth.allowed = true;
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("普通模式保留源运行创建时间的 UTC 口径", () => {
  renderPublic(
    <MemoryRouter>
      <AnalysisReportView document={reportFixture()} />
    </MemoryRouter>,
  );
  expect(
    screen.getByText(/源运行创建时间（UTC）；包含开始，不包含结束/),
  ).toBeVisible();
});

it("显示固定范围和未知分母，JSON变化不冒充决策或收益", () => {
  const reportPath = "/history/reports/report-a?returnTo=%2Fruns%3Fpage%3D2";
  render(
    <MemoryRouter initialEntries={[reportPath]}>
      <AnalysisReportView document={reportFixture()} />
    </MemoryRouter>,
  );
  expect(screen.getByText(/明确指定的 1 个规则运行/)).toBeInTheDocument();
  expect(
    screen.getByText(/源运行创建时间（UTC）；包含开始，不包含结束/),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole("tab", { name: "行为变化" }));
  expect(screen.getByText("1/1（100.0%）")).toBeVisible();
  expect(screen.getAllByText("不可计算（0/0）").length).toBeGreaterThan(0);
  expect(
    screen.getByText(/未指定决策字段；整体 JSON 变化不等于策略决策变化/),
  ).toBeInTheDocument();
  expect(screen.getByText(/准确率与收益均不可计算/)).toBeVisible();
  fireEvent.click(screen.getByRole("tab", { name: "耗时口径" }));
  expect(
    screen.getByText(/回放复用快照，耗时差异不代表生产提速/),
  ).toBeVisible();
  fireEvent.click(screen.getByRole("tab", { name: "样本与证据" }));
  const sourceLink = screen.getByRole("link", { name: "source-1" });
  const target = new URL(
    sourceLink.getAttribute("href") ?? "",
    "http://localhost",
  );
  expect(target.pathname).toBe("/runs/source-1");
  expect(target.searchParams.get("returnTo")).toBe(
    `${reportPath}&section=evidence`,
  );
  expect(screen.queryByText("snapshot-1")).not.toBeInTheDocument();
});

it("证据按默认页容量分页，选中报告切换时重置分页", () => {
  const document = reportFixture();
  const first = document.statistics.evidence[0];
  const lastSource = `s-${ReportDisplay.evidencePageSize}`;
  document.statistics.evidence = Array.from(
    { length: ReportDisplay.evidencePageSize + 1 },
    (_, index) => ({
      ...first,
      source_run_id: `s-${index}`,
      replay_run_id: `r-${index}`,
    }),
  );
  document.statistics.sample_count = ReportDisplay.evidencePageSize + 1;
  const view = render(
    <MemoryRouter>
      <AnalysisReportView document={document} />
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByRole("tab", { name: "样本与证据" }));
  expect(
    screen.queryByRole("link", { name: lastSource }),
  ).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  expect(screen.getByRole("link", { name: lastSource })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("tab", { name: "范围与版本" }));
  expect(
    screen.queryByRole("link", { name: lastSource }),
  ).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("tab", { name: "样本与证据" }));
  expect(screen.getByRole("link", { name: lastSource })).toBeInTheDocument();
  view.rerender(
    <MemoryRouter>
      <AnalysisReportView document={reportFixture("report-b")} />
    </MemoryRouter>,
  );
  expect(screen.getByRole("link", { name: "source-1" })).toBeInTheDocument();
});

it("普通报告只走本人接口，身份不匹配报错，重试能恢复", async () => {
  let fail = true;
  const request = vi.fn(async () =>
    Response.json(reportFixture(fail ? "wrong" : "report-a")),
  );
  vi.stubGlobal("fetch", request);
  render(
    <MemoryRouter>
      <HistoryReportLoader reportId="report-a" />
    </MemoryRouter>,
  );
  await screen.findByRole("button", { name: "重试" });
  expect(screen.queryByRole("article")).not.toBeInTheDocument();
  expect(request.mock.calls.length).toBe(1);
  fail = false;
  fireEvent.click(screen.getByRole("button", { name: "重试" }));
  await screen.findByRole("article", { name: "确定性分析报告" });
  expect(request).toHaveBeenCalledWith(
    "/admin/platform/history/reports/report-a",
    expect.objectContaining({ signal: expect.any(AbortSignal) }),
  );
});

it("旧计划无artifact明确不足，选择摘要才请求计划专用报告", async () => {
  const request = vi.fn(async () => Response.json(reportFixture()));
  vi.stubGlobal("fetch", request);
  const schedule = { scheduleId: "schedule-a", triggerId: "trigger-a" };
  const view = render(
    <MemoryRouter>
      <ReportArtifacts items={[]} truncated={false} schedule={schedule} />
    </MemoryRouter>,
  );
  expect(screen.getByText(/未关联确定性分析报告/)).toBeInTheDocument();
  const doc = reportFixture();
  view.rerender(
    <MemoryRouter>
      <ReportArtifacts
        schedule={schedule}
        truncated
        items={[
          {
            id: doc.id,
            report_digest: doc.report_digest,
            created_at: doc.created_at,
            policy_id: "policy-a",
            sample_count: 1,
            comparison_mode: "ORIGINAL_RECHECK",
          },
        ]}
      />
    </MemoryRouter>,
  );
  expect(request).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "查看报告 report-a" }));
  await screen.findByRole("article", { name: "确定性分析报告" });
  expect(request).toHaveBeenCalledWith(
    "/admin/platform/schedules/schedule-a/triggers/trigger-a/reports/report-a",
    expect.anything(),
  );
  expect(screen.getByText(/当前列表不完整/)).toBeInTheDocument();
});

it("撤权清除正文且不请求，新报告不会被旧响应覆盖", async () => {
  let resolveOld: (response: Response) => void = () => {};
  const request = vi.fn((path: string) =>
    path.endsWith("report-a")
      ? new Promise<Response>((resolve) => {
          resolveOld = resolve;
        })
      : Promise.resolve(Response.json(reportFixture("report-b"))),
  );
  vi.stubGlobal("fetch", request);
  const view = render(
    <MemoryRouter>
      <HistoryReportLoader reportId="report-a" />
    </MemoryRouter>,
  );
  await waitFor(() => expect(request).toHaveBeenCalledTimes(1));
  view.rerender(
    <MemoryRouter>
      <HistoryReportLoader reportId="report-b" />
    </MemoryRouter>,
  );
  await screen.findByText("report-b");
  await act(async () => {
    resolveOld(Response.json(reportFixture()));
  });
  expect(screen.queryByText("report-a")).not.toBeInTheDocument();
  auth.allowed = false;
  view.rerender(
    <MemoryRouter>
      <HistoryReportLoader reportId="report-b" />
    </MemoryRouter>,
  );
  expect(
    screen.getByText(/没有读取此确定性报告所需的权限/),
  ).toBeInTheDocument();
  expect(screen.queryByRole("article")).not.toBeInTheDocument();
  expect(request).toHaveBeenCalledTimes(2);
});

it("响应边界拒绝模型伪造收益与不认识的报告协议", () => {
  const document = reportFixture();
  expect(
    historyReportSchema.safeParse({
      ...document,
      statistics: {
        ...document.statistics,
        labels: { status: "AVAILABLE", accuracy: 0.99, benefit: 10 },
      },
    }).success,
  ).toBe(false);
  expect(
    historyReportSchema.safeParse({
      ...document,
      statistics: { ...document.statistics, schema_version: 2 },
    }).success,
  ).toBe(false);
});

it("本人运行先按需查询摘要，再独立读取指定报告；无数据权限不发请求", async () => {
  const doc = reportFixture();
  const request = vi.fn(async (path: string) =>
    Response.json(
      path.includes("agent-runs")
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
        : doc,
    ),
  );
  vi.stubGlobal("fetch", request);
  const view = render(
    <MemoryRouter>
      <AgentRunReports runId="parent" />
    </MemoryRouter>,
  );
  expect(request).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "查看本次分析报告" }));
  fireEvent.click(
    await screen.findByRole("button", { name: "查看报告 report-a" }),
  );
  await screen.findByRole("article", { name: "确定性分析报告" });
  expect(request.mock.calls.map(([path]) => path)).toEqual([
    "/admin/platform/history/agent-runs/parent/reports",
    "/admin/platform/history/reports/report-a",
  ]);
  auth.allowed = false;
  view.rerender(
    <MemoryRouter>
      <AgentRunReports runId="parent" />
    </MemoryRouter>,
  );
  expect(screen.getByText(/需要运行和数据读取权限/)).toBeInTheDocument();
  expect(screen.queryByRole("article")).not.toBeInTheDocument();
  expect(request).toHaveBeenCalledTimes(2);
});
