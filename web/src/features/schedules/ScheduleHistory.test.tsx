/** 报告仅调用计划投影接口，草稿链接进入普通审核，权限不够时不发敏感请求。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import { MemoryRouter } from "react-router-dom";
import { ScheduleHistory } from "./ScheduleHistory";
const auth = vi.hoisted(() => ({ permissions: ["read", "edit", "data.read"] }));
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    can: (permission: string) => auth.permissions.includes(permission),
  }),
}));
let reportStatus: number;
let result: Record<string, unknown> | null;
let errorCode: string | null;
const paths: string[] = [];
beforeEach(() => {
  auth.permissions = ["read", "edit", "data.read"];
  reportStatus = 200;
  result = { conclusion: "需要进一步人工核验" };
  errorCode = null;
  paths.length = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      const path = String(input);
      paths.push(path);
      if (path.endsWith("/report"))
        return reportStatus === 200
          ? Response.json({
              schedule_id: "schedule-a",
              trigger_id: "trigger-a",
              schedule_revision: 3,
              run_id: "run-private",
              status: errorCode ? "FAILED" : "SUCCEEDED",
              result,
              error_code: errorCode,
              drafts: [
                {
                  id: "draft-a",
                  policy_id: "policy-a",
                  revision: 2,
                  status: "DRAFT",
                },
              ],
              drafts_truncated: false,
            })
          : Response.json(
              { error: { code: "FORBIDDEN", message: "报告读取被拒绝" } },
              { status: reportStatus },
            );
      if (path.includes("/triggers?"))
        return Response.json({
          items: [
            {
              id: "trigger-a",
              revision: 3,
              status: "SUCCEEDED",
              run_id: "run-private",
              window_start: "2026-10-23T00:00:00Z",
              window_end: "2026-10-23T01:00:00Z",
            },
          ],
          total: 1,
        });
      throw new Error(`禁止额外访问 ${path}`);
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
function mount() {
  render(
    <MemoryRouter>
      <ScheduleHistory
        scheduleId="schedule-a"
        name="巡检计划"
        onClose={() => {}}
      />
    </MemoryRouter>,
  );
}
it("展示来源、报告与草稿链接，不读取服务身份的通用运行", async () => {
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "分析报告" }));
  fireEvent.click(await screen.findByText("查看模型最终输出（非确定性统计）"));
  await screen.findByText(/需要进一步人工核验/);
  expect(screen.getByText(/未关联确定性分析报告/)).toBeInTheDocument();
  expect(
    screen.getByText(/来源计划：schedule-a · 触发：trigger-a/),
  ).toBeInTheDocument();
  expect(
    screen.getByRole("link", { name: "查看草稿 draft-a" }),
  ).toHaveAttribute("href", "/policies/policy-a?change=draft-a");
  expect(paths).toContain("/admin/platform/schedules/schedule-a/triggers/trigger-a/report");
  expect(
    paths.some(
      (path) => path.includes("/runs/") || path.includes("/agent-runs/"),
    ),
  ).toBe(false);
  expect(
    screen.queryByRole("button", { name: /恢复|发布/ }),
  ).not.toBeInTheDocument();
});
it("缺 data.read 时历史可读但没有报告入口", async () => {
  auth.permissions = ["read", "edit"];
  mount();
  await screen.findByText("trigger-a");
  expect(
    screen.queryByRole("button", { name: "分析报告" }),
  ).not.toBeInTheDocument();
  expect(paths.some((path) => path.endsWith("/report"))).toBe(false);
});
it("尚无最终结果或失败时仍展示已生成草稿和受控错误码", async () => {
  result = null;
  errorCode = "MODEL_UNAVAILABLE";
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "分析报告" }));
  await screen.findByText(/运行错误码：MODEL_UNAVAILABLE/);
  expect(screen.getByText(/服务端尚无模型最终输出/)).toBeInTheDocument();
  expect(
    screen.getByRole("link", { name: "查看草稿 draft-a" }),
  ).toBeInTheDocument();
});
it("服务端拒绝报告后保留历史与重试入口", async () => {
  reportStatus = 403;
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "分析报告" }));
  await screen.findByText(/报告读取被拒绝/);
  expect(screen.getByText("trigger-a")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "重试" })).toBeInTheDocument();
});
