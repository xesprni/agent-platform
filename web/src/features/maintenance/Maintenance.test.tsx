/** 使用真实组件与统一传输层，浏览器会话与发布操作使用本地替身。 */
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  render,
  screen,
  within,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import {
  DebugModeProvider,
  publicText,
  DiagnosticText,
} from "../../components/DebugMode";
import { JsonView, Feedback, ToastProvider } from "../../components/ui";
import { Layout } from "../../app/Layout";
import { ApiError, errorMessage, responseError } from "../../api/client";
import { TestStorage } from "../../test-support/storage";
import LogsPage from "./LogsPage";
import UpdatesPage from "./UpdatesPage";

const auth = { allowed: true };
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({ can: () => auth.allowed, user: { username: "测试成员" } }),
}));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  auth.allowed = true;
});
function workspace(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <DebugModeProvider>
        <ToastProvider>
          <Routes>
            <Route element={<Layout />}>
              <Route
                path="/"
                element={
                  <>
                    <Feedback
                      error={errorMessage(
                        new ApiError(
                          500,
                          "CLI_UPGRADE_RESULT_UNKNOWN",
                          "请核验安装状态",
                          "trace-example",
                        ),
                      )}
                    />
                    <JsonView
                      value={{
                        trace_id: "json-trace",
                        digest: "hidden",
                        request_id: "hidden-request",
                        correlation_id: "hidden-correlation",
                        stack_trace: "hidden-stack",
                        traceback: "hidden-backtrace",
                        traceId: "hiddenTrace",
                        requestId: "hiddenRequest",
                        correlationId: "hiddenCorrelation",
                        stackTrace: "hiddenStack",
                        errorCode: "hiddenCode",
                        result: "实际结果",
                      }}
                    />
                  </>
                }
              />
              <Route path="/system/logs" element={<LogsPage />} />
            </Route>
          </Routes>
        </ToastProvider>
      </DebugModeProvider>
    </MemoryRouter>,
  );
}
it("默认七个常用入口，展开专业工具，切换后现有提示和证据立即更新并持久化", async () => {
  vi.stubGlobal("localStorage", new TestStorage());
  const user = userEvent.setup();
  const mounted = workspace("/");
  const nav = within(screen.getByRole("navigation", { name: "主导航" }));
  expect(nav.getAllByRole("link").map((link) => link.textContent)).toEqual([
    "工作台",
    "智能对话",
    "Agent 与 CLI 接入",
    "助手团队",
    "知识与技能",
    "自动化任务",
    "系统设置",
  ]);
  expect(nav.queryByText("系统日志排查")).toBeNull();
  await user.click(nav.getByRole("button", { name: "高级能力" }));
  expect(nav.getByText("工作流列表")).toBeVisible();
  await user.click(nav.getByRole("button", { name: "高级能力" }));
  expect(nav.queryByText("工作流列表")).toBeNull();
  expect(await screen.findByRole("alert")).toHaveTextContent("请核验安装状态");
  expect(document.body).not.toHaveTextContent(
    /CLI_UPGRADE_RESULT_UNKNOWN|trace-example|json-trace|hidden|原文视图/,
  );
  await user.click(screen.getByRole("button", { name: "调试模式" }));
  expect(screen.getByRole("alert")).toHaveTextContent(
    /CLI_UPGRADE_RESULT_UNKNOWN.*trace-example/,
  );
  expect(nav.getByText("系统日志排查")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "复制追踪号" }));
  expect(await navigator.clipboard.readText()).toBe("trace-example");
  expect(document.body).toHaveTextContent("json-trace");
  for (const label of ["Trace", "Request", "Correlation", "Stack", "Code"])
    expect(document.body).toHaveTextContent("hidden" + label);
  mounted.unmount();
  workspace("/");
  await user.click(screen.getByRole("button", { name: "调试模式已开启" }));
  expect(document.body).not.toHaveTextContent(
    /trace-example|json-trace|原文视图|hidden/,
  );
});
it("日志页默认拒绝直达读取，开启后可按追踪号检索、分页、复制并在关闭时移除正文", async () => {
  vi.stubGlobal("localStorage", new TestStorage());
  const user = userEvent.setup();
  const fetcher = vi.fn(async (path: string) =>
    path.endsWith("/logs")
      ? Response.json(["api.log", "worker.log"])
      : Response.json({
          lines: [path.includes("before=") ? "更早记录" : "最新日志"],
          before: 500,
        }),
  );
  vi.stubGlobal("fetch", fetcher);
  workspace("/system/logs");
  expect(fetcher).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "调试模式" }));
  await screen.findByText("最新日志");
  const navigation = within(screen.getByRole("navigation", { name: "主导航" }));
  const current = navigation.getByRole("link", { name: "系统日志排查" });
  expect(current).toHaveClass("active");
  expect(current).toHaveAttribute("aria-current", "page");
  expect(
    navigation.getByRole("link", { name: "系统设置" }),
  ).not.toHaveAttribute("aria-current");
  await user.type(screen.getByLabelText("追踪号 trace_id"), "trace-7");
  await user.type(screen.getByLabelText("关键词"), "订单");
  await user.click(screen.getByText("查询最新"));
  await user.click(await screen.findByText("查看更早记录"));
  expect(await screen.findByText("更早记录")).toBeVisible();
  expect(fetcher.mock.calls.at(-1)?.[0]).toContain("trace_id=trace-7");
  await user.click(screen.getByRole("button", { name: "复制内容" }));
  expect(await navigator.clipboard.readText()).toBe("更早记录");
  await user.click(screen.getByRole("button", { name: "重置筛选" }));
  expect(await screen.findByText("最新日志")).toBeVisible();
  expect(screen.getByLabelText("关键词")).toHaveValue("");
  expect(screen.getByLabelText("追踪号 trace_id")).toHaveValue("");
  expect(fetcher.mock.calls.at(-1)?.[0]).toMatch(
    /search\?file=api.log&limit=100$/,
  );
  await user.click(screen.getByRole("button", { name: "调试模式已开启" }));
  expect(screen.queryByText("更早记录")).toBeNull();
});
it("普通用户不能通过调试偏好越权", () => {
  auth.allowed = false;
  const fetcher = vi.fn();
  vi.stubGlobal("fetch", fetcher);
  render(
    <DebugModeProvider initial>
      <LogsPage />
      <UpdatesPage />
    </DebugModeProvider>,
  );
  expect(screen.getAllByRole("status")).toHaveLength(2);
  expect(fetcher).not.toHaveBeenCalled();
});
it("系统更新二次确认绑定同一版本、摘要和代号，刷新只读进度", async () => {
  const user = userEvent.setup();
  const generation = crypto.randomUUID();
  const digest = "sha256:" + "a".repeat(64);
  let submitted = false;
  const writes: string[] = [];
  const fetcher = vi.fn(async (path: string, init: RequestInit) => {
    const status = {
      current: submitted ? "1.0.2" : "1.0.1",
      server_configured: true,
      executor_configured: true,
      progress: {
        generation,
        phase: submitted ? "succeeded" : "idle",
        events: [],
      },
    };
    if (path.endsWith("/status")) return Response.json(status);
    if (path.endsWith("/check"))
      return Response.json({
        ...status,
        available: true,
        release: {
          version: "1.0.2",
          image: "registry.test/a@" + digest,
          published: "2026-12-24",
          minimum_version: "1.0.1",
          security_required: true,
          schema_version: 1,
          expires_at: "2099-01-01T00:00:00Z",
          database_backward_compatible: true,
          changelog: "新增团队协作",
        },
      });
    writes.push(String(init.body));
    submitted = true;
    return Response.json({
      generation: crypto.randomUUID(),
      phase: "pulling",
      target: "1.0.2",
      events: ["下载已开始"],
    });
  });
  vi.stubGlobal("fetch", fetcher);
  render(<UpdatesPage />);
  expect(await screen.findByText("当前版本 1.0.1")).toBeVisible();
  expect(fetcher).toHaveBeenCalledTimes(1);
  await user.click(screen.getByText("检查更新"));
  expect(await screen.findByText("新增团队协作")).toBeVisible();
  await user.click(screen.getByText("一键更新"));
  expect(screen.getByRole("alertdialog")).toHaveTextContent(digest);
  await user.click(screen.getByText("取消"));
  expect(writes).toHaveLength(0);
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  await user.click(screen.getByText("一键更新"));
  await user.click(screen.getByText("确认安装"));
  expect(await screen.findByText("下载已开始")).toBeVisible();
  await user.click(screen.getByText("刷新状态"));
  expect(await screen.findByText(/更新成功/)).toBeVisible();
  expect(JSON.parse(writes[0])).toEqual({
    version: "1.0.2",
    digest,
    generation,
  });
  expect(writes).toHaveLength(1);
});

it.each([
  ["rolled_back", "已恢复原版本", false],
  ["failed", "自动安装已锁定，需管理员手动核验", true],
])(
  "打开页面可恢复 %s 状态且不会自动调用发布站",
  async (phase, label, manual) => {
    const calls = vi.fn(async () =>
      Response.json({
        current: "1.0.1",
        server_configured: true,
        executor_configured: true,
        progress: {
          generation: crypto.randomUUID(),
          phase,
          target: "1.0.2",
          manual_recovery: manual,
          events: ["请核对服务状态"],
        },
      }),
    );
    vi.stubGlobal("fetch", calls);
    render(<UpdatesPage />);
    expect(await screen.findByText("请核对服务状态")).toBeVisible();
    expect(document.body).toHaveTextContent(String(label));
    expect(calls).toHaveBeenCalledTimes(1);
    expect(calls).toHaveBeenCalledWith(
      "/admin/platform/system/updates/status",
      expect.anything(),
    );
    expect(screen.queryByText("一键更新")).toBeNull();
  },
);

it("普通模式只显示运行建议，打开调试能复制追踪号、读取内部编号和诊断详情", async () => {
  vi.stubGlobal("localStorage", new TestStorage());
  const user = userEvent.setup();
  const uuid = crypto.randomUUID();
  const hash = "a".repeat(64);
  const { RunSummary } = await import("../runs/RunSummary");
  render(
    <MemoryRouter>
      <DebugModeProvider>
        <Routes>
          <Route element={<Layout />}>
            <Route
              path="/"
              element={
                <RunSummary
                  run={{
                    id: uuid,
                    kind: "AGENT",
                    status: "FAILED",
                    request_trace_id: "trace-job",
                    business_id: uuid,
                    error: {
                      code: "HTTP_500",
                      message: "服务繁忙，请稍后核对状态。",
                      metadata: { digest: hash },
                    },
                  }}
                />
              }
            />
          </Route>
        </Routes>
      </DebugModeProvider>
    </MemoryRouter>,
  );
  expect(document.body).toHaveTextContent("服务繁忙，请稍后核对状态。");
  for (const value of [
    uuid,
    hash,
    "trace-job",
    "HTTP_500",
    "原文视图",
    "完整运行记录",
  ])
    expect(document.body).not.toHaveTextContent(value);
  await user.click(screen.getByRole("button", { name: "调试模式" }));
  expect(document.body).toHaveTextContent("trace-job");
  expect(document.body).toHaveTextContent(uuid);
  await user.click(screen.getByText("原文视图"));
  expect(document.body).toHaveTextContent("HTTP_500");
  expect(document.body).toHaveTextContent(hash);
  await user.click(screen.getByRole("button", { name: "调试模式已开启" }));
  for (const value of [
    uuid,
    hash,
    "trace-job",
    "HTTP_500",
    "原文视图",
    "完整运行记录",
  ])
    expect(document.body).not.toHaveTextContent(value);
});

it("普通模式剥离技术错误，不误删正常术语，非 JSON 错误给出完整建议", () => {
  const message = "请联系管理员";
  for (const code of [
    "FORBIDDEN",
    "UNAUTHENTICATED",
    "CANCELLED",
    "HTTP 503",
  ]) {
    expect(publicText(message + "（" + code + "）")).toBe(message);
  }
  for (const term of [
    "API",
    "CLI",
    "AI",
    "SQL",
    "URL",
    "SSO",
    "UTC",
    "MFA",
    "TLS",
    "SSL",
    "CSV",
    "PDF",
  ]) {
    const text = "工具（" + term + "）";
    expect(publicText(text)).toBe(text);
  }
  const error = errorMessage(responseError(502, null));
  const view = render(<DiagnosticText value={error} />);
  expect(view.container.textContent).toBe(
    "操作未完成，请核对当前状态或联系管理员。",
  );
  view.rerender(
    <DebugModeProvider initial>
      <DiagnosticText value={error} />
    </DebugModeProvider>,
  );
  expect(view.container.textContent).toBe(error);
});

it.each([
  "FORBIDDEN",
  "UNAUTHENTICATED",
  "CANCELLED",
  "CONFLICT",
  "UNAUTHORIZED",
  "NOT_FOUND",
])("普通视图清理裸错误码 %s，调试视图保留原文", (code) => {
  const raw = `登录（SSO）失败，${code}，请重试`;
  expect(publicText(raw)).toBe("登录（SSO）失败，操作未完成，请重试");
  expect(publicText("失败(" + code + ")")).toBe("失败");
  const view = render(<DiagnosticText value={code} />);
  expect(view.container).toHaveTextContent(
    "操作未完成，请核对当前状态或联系管理员。",
  );
  view.rerender(
    <DebugModeProvider initial>
      <DiagnosticText value={code} />
    </DebugModeProvider>,
  );
  expect(view.container.textContent).toBe(code);
});

it.each([409, 403, 422, 503])(
  "安装返回 %i 时仅结果未知进入轮询，拒绝提示保留到再次检查",
  async (code) => {
    const generation = crypto.randomUUID();
    const status = {
      current: "1.0.1",
      server_configured: true,
      executor_configured: true,
      progress: { generation, phase: "idle" },
    };
    const user = userEvent.setup();
    let reads = 0;
    const fetcher = vi.fn(async (path: string, init: RequestInit) => {
      if (path.endsWith("/status")) {
        reads++;
        return Response.json({
          ...status,
          progress: {
            ...status.progress,
            generation: reads > 1 ? crypto.randomUUID() : generation,
          },
        });
      }
      if (path.endsWith("/check")) {
        expect(init.method).toBe("POST");
        return Response.json({
          ...status,
          available: true,
          release: {
            version: "1.0.2",
            minimum_version: "1.0.1",
            schema_version: 1,
            expires_at: "2099-01-01T00:00:00Z",
            changelog: "修复问题",
            security_required: false,
            database_backward_compatible: true,
            published: "2026-12-24",
            image: "registry.test/demo@sha256:" + "a".repeat(64),
          },
        });
      }
      return Response.json(
        { error: { code: "FORBIDDEN", message: "请核对更新状态" } },
        { status: code },
      );
    });
    vi.stubGlobal("fetch", fetcher);
    render(<UpdatesPage />);
    await user.click(await screen.findByText("检查更新"));
    await user.click(await screen.findByText("一键更新"));
    const timer = vi.spyOn(window, "setTimeout");
    await user.click(screen.getByText("确认安装"));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "请核对更新状态",
    );
    expect(timer.mock.calls.some(([, delay]) => delay === 2000)).toBe(
      code === 503,
    );
    expect(reads).toBe(1);
    if (code === 503) {
      expect(screen.queryByText("一键更新")).toBeNull();
      expect(screen.getByText(/正在重新连接/)).toBeVisible();
    } else {
      expect(screen.getByText("一键更新")).toBeDisabled();
      await user.click(screen.getByText("刷新状态"));
      expect(reads).toBe(2);
      expect(screen.getByRole("alert")).toHaveTextContent("请核对更新状态");
      await user.click(screen.getByText("检查更新"));
      await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    }
  },
);
