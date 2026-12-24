/** 只读回执核验：真实运行发现、状态区别、权限/身份校验和迟到结果隔离。 */
import { afterEach, expect, it, vi } from "vitest";
import { act,
  cleanup,
  fireEvent,
  screen,
  waitFor,
  within } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import userEvent from "@testing-library/user-event";
import { OverlayActivityScope } from "../../components/ui";
import { DatabaseExecutionReceipts } from "./DatabaseExecutionReceipts";
const access = vi.hoisted(() => ({
  permissions: ["read", "execute"],
  user: "user",
}));
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    can: (permission: string) => access.permissions.includes(permission),
    user: { tenant_id: "tenant", id: access.user },
  }),
}));
const summary = {
  execution_id: "execution",
  run_id: "run",
  connection_id: "source",
  connection_revision: 3,
  status: "OUTCOME_UNKNOWN",
  completion_state: "unknown",
  error_code: "DATABASE_OUTCOME_UNKNOWN",
  source_error_code: null,
  created_at: "2026-10-26T12:00:00+00:00",
  observed_at: null,
};
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  access.permissions = ["read", "execute"];
  access.user = "user";
});
async function open() {
  await userEvent.click(
    screen.getByRole("button", { name: "核验数据库执行回执" }),
  );
  await screen.findByRole("button", { name: "读取回执详情" });
  await userEvent.click(screen.getByRole("button", { name: "读取回执详情" }));
}
it("按run发现执行编号后只GET核验，未知不提供重发且重读详情失败隐藏旧事实", async () => {
  const paths: string[] = [];
  let fail = false;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      expect(options?.method ?? "GET").toBe("GET");
      paths.push(url);
      if (url.includes("?"))
        return Response.json({ items: [summary], total: 1 });
      if (fail)
        return Response.json(
          { error: { code: "FORBIDDEN", message: "权限已撤销" } },
          { status: 403 },
        );
      return Response.json({ ...summary, result: null });
    }),
  );
  render(<DatabaseExecutionReceipts runId="run" />);
  expect(paths).toEqual([]);
  await open();
  await screen.findByText(/执行结果尚未确认，可能已经产生副作用/);
  expect(paths).toEqual([
    "/admin/platform/database-executions?run_id=run&offset=0&limit=25",
    "/admin/platform/database-executions/execution",
  ]);
  expect(
    screen.queryByRole("button", { name: /重发|重新执行/ }),
  ).not.toBeInTheDocument();
  fail = true;
  fireEvent.click(screen.getByRole("button", { name: "刷新此回执" }));
  await screen.findByText(/权限已撤销/);
  expect(
    screen.queryByText("DATABASE_OUTCOME_UNKNOWN"),
  ).not.toBeInTheDocument();
});
it.each(["rows", "command"])(
  "%s结果明确显示空结果/命令、受理状态和未知影响行数",
  async (kind) => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) =>
        url.includes("?")
          ? Response.json({
              items: [
                {
                  ...summary,
                  status: "COMPLETED",
                  completion_state: "accepted",
                },
              ],
              total: 1,
            })
          : Response.json({
              ...summary,
              status: "COMPLETED",
              completion_state: "accepted",
              result: {
                execution_id: "execution",
                result_kind: kind,
                completion_state: "accepted",
                columns: [{ name: "id", type: "INTEGER" }],
                rows: [],
                returned_rows: 0,
                truncated: false,
                affected_rows: null,
                rowcount_semantics: "unknown",
                connection_revision: 3,
                captured_at: summary.created_at,
                evidence_ref: "receipt:execution",
                source_job_id: "job-1",
              },
            }),
      ),
    );
    render(<DatabaseExecutionReceipts runId="run" />);
    await open();
    await screen.findByText(/源端仅确认受理，不能当作执行完成/);
    expect(
      screen.getByText(kind === "rows" ? "行结果集" : "命令回执"),
    ).toBeInTheDocument();
    expect(screen.queryByText("job-1")).not.toBeInTheDocument();
    expect(
      within(screen.getByRole("region", { name: "执行结果" })).getByText(
        "影响行数",
      ).nextElementSibling,
    ).toHaveTextContent("未知");
    expect(screen.queryByText(/^"?execution_id"?$/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "技术信息" }));
    expect(screen.getByText("job-1")).toBeInTheDocument();
    expect(screen.queryByText(/^"?execution_id"?$/)).not.toBeInTheDocument();
    if (kind === "rows")
      expect(
        screen.getByText("空结果集（0 行），属于行结果。"),
      ).toBeInTheDocument();
    else expect(screen.queryByText(/空结果集/)).not.toBeInTheDocument();
  },
);
it("概况与结果独立分组，保留真实零值和匹配含义，技术证据及原文按需展开", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      url.includes("?")
        ? Response.json({
            items: [
              {
                ...summary,
                status: "COMPLETED",
                completion_state: "completed",
                error_code: null,
              },
            ],
            total: 1,
          })
        : Response.json({
            ...summary,
            status: "COMPLETED",
            completion_state: "completed",
            error_code: null,
            observed_at: "2026-02-30T12:00:00+00:00",
            result: {
              execution_id: "execution",
              result_kind: "command",
              completion_state: "completed",
              affected_rows: 0,
              rowcount_semantics: "matched",
              elapsed_ms: 0,
              connection_revision: 3,
              captured_at: summary.created_at,
              evidence_ref: "receipt:execution",
              credential_generation: "generation-2",
            },
          }),
    ),
  );
  render(<DatabaseExecutionReceipts runId="run" />);
  await open();
  const overview = await screen.findByRole("region", { name: "执行概况" });
  expect(within(overview).getByText("已记录结果")).toBeInTheDocument();
  expect(within(overview).getByText("已完成")).toBeInTheDocument();
  const result = screen.getByRole("region", { name: "执行结果" });
  expect(within(result).getByText("命令回执")).toBeInTheDocument();
  expect(within(result).getByText("0")).toBeInTheDocument();
  expect(within(result).getByText("0 ms")).toBeInTheDocument();
  expect(
    within(result).getByText("匹配行数（不保证实际改变）"),
  ).toBeInTheDocument();
  expect(
    screen.queryByRole("region", { name: "返回数据" }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole("region", { name: "错误信息" }),
  ).not.toBeInTheDocument();
  expect(screen.getByText("2026-02-30T12:00:00+00:00")).toBeInTheDocument();
  expect(screen.queryByText("generation-2")).not.toBeInTheDocument();
  expect(screen.queryByText(/^"?execution_id"?$/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "技术信息" }));
  expect(screen.getByText("generation-2")).toBeInTheDocument();
  expect(screen.getByText("receipt:execution")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "技术信息" }));
  expect(screen.queryByText("generation-2")).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "完整回执原文" }));
  const rawReceipt = screen.getByRole("region", { name: "完整回执原文" });
  const tree = within(rawReceipt).getByRole("group", { name: "JSON 数据" });
  expect(within(tree).getAllByText(/^"?execution_id"?$/)).toHaveLength(1);
  await userEvent.click(
    within(tree).getByRole("button", { name: "展开 result" }),
  );
  expect(within(tree).getAllByText(/^"?execution_id"?$/)).toHaveLength(2);
  await userEvent.click(
    within(rawReceipt).getByRole("button", { name: "原文视图" }),
  );
  expect(
    rawReceipt.textContent?.match(/"execution_id"\s*:\s*"execution"/g),
  ).toHaveLength(2);
  await userEvent.click(screen.getByRole("button", { name: "完整回执原文" }));
  expect(screen.queryByText(/^"?execution_id"?$/)).not.toBeInTheDocument();
  expect(fetch).toHaveBeenCalledTimes(2);
});
it("错误run目录拒绝展示；权限撤销不发请求，换运行后旧详情不能出现", async () => {
  let finish: ((response: Response) => void) | undefined;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      if (url.includes("run_id=other"))
        return Response.json({ items: [summary], total: 1 });
      if (url.includes("?"))
        return Response.json({ items: [summary], total: 1 });
      return new Promise<Response>((resolve) => {
        finish = resolve;
      });
    }),
  );
  const view = render(<DatabaseExecutionReceipts runId="run" />);
  await open();
  view.rerender(<DatabaseExecutionReceipts runId="other" />);
  await act(async () => finish?.(Response.json({ ...summary, result: null })));
  expect(
    screen.queryByText("DATABASE_OUTCOME_UNKNOWN"),
  ).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "核验数据库执行回执" }));
  await screen.findByText(/服务端响应与接口契约不一致/);
  const calls = vi.mocked(fetch).mock.calls.length;
  access.permissions = ["read"];
  view.rerender(<DatabaseExecutionReceipts runId="other" />);
  expect(
    screen.queryByRole("button", { name: "核验数据库执行回执" }),
  ).not.toBeInTheDocument();
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(calls));
});

it("内联目录自动分页，只有选择单项才读正文，关闭详情保留同一目录和页码", async () => {
  const paths: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      expect(options?.method ?? "GET").toBe("GET");
      paths.push(url);
      if (url.includes("?"))
        return Response.json({
          items: [
            {
              ...summary,
              execution_id: url.includes("offset=25") ? "second" : "first",
            },
          ],
          total: 26,
        });
      return Response.json({
        ...summary,
        execution_id: "second",
        result: null,
      });
    }),
  );
  render(<DatabaseExecutionReceipts runId="run" variant="inline" />);
  await screen.findByText("first");
  expect(
    screen.queryByRole("button", { name: "核验数据库执行回执" }),
  ).not.toBeInTheDocument();
  expect(paths).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await screen.findByText("second");
  const directory = screen.getByRole("region", { name: "数据库执行回执目录" });
  expect(screen.getByText("第 2 页")).toBeInTheDocument();
  expect(paths).toHaveLength(2);
  fireEvent.click(screen.getByRole("button", { name: "读取回执详情" }));
  const drawer = await screen.findByRole("dialog", {
    name: "数据库执行回执详情",
  });
  await within(drawer).findByText("DATABASE_OUTCOME_UNKNOWN");
  expect(directory).toBeInTheDocument();
  await userEvent.click(
    within(drawer).getByRole("button", { name: "完整回执原文" }),
  );
  const rawReceipt = within(drawer).getByRole("region", {
    name: "完整回执原文",
  });
  const tree = within(rawReceipt).getByRole("group", { name: "JSON 数据" });
  expect(within(tree).getByText(/^"?execution_id"?$/)).toBeInTheDocument();
  expect(within(tree).getByText(/^"?second"?$/)).toBeInTheDocument();
  fireEvent.click(within(drawer).getByRole("button", { name: "关闭侧栏" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(screen.getByRole("region", { name: "数据库执行回执目录" })).toBe(
    directory,
  );
  expect(screen.getByText("第 2 页")).toBeInTheDocument();
  expect(paths).toEqual([
    "/admin/platform/database-executions?run_id=run&offset=0&limit=25",
    "/admin/platform/database-executions?run_id=run&offset=25&limit=25",
    "/admin/platform/database-executions/second",
  ]);
});

it("未活动时零读取，失活取消目录，迟到结果丢弃；重新进入只自动读取当前页", async () => {
  let finish: ((response: Response) => void) | undefined;
  let signal: AbortSignal | null | undefined;
  let requests = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (_url: string, options?: RequestInit) => {
      requests += 1;
      if (requests === 1) {
        signal = options?.signal;
        return new Promise<Response>((resolve) => {
          finish = resolve;
        });
      }
      return Response.json({ items: [summary], total: 1 });
    }),
  );
  const view = render(
    <DatabaseExecutionReceipts runId="run" variant="inline" active={false} />,
  );
  expect(fetch).not.toHaveBeenCalled();
  view.rerender(
    <DatabaseExecutionReceipts runId="run" variant="inline" active />,
  );
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1));
  view.rerender(
    <DatabaseExecutionReceipts runId="run" variant="inline" active />,
  );
  expect(fetch).toHaveBeenCalledTimes(1);
  view.rerender(
    <DatabaseExecutionReceipts runId="run" variant="inline" active={false} />,
  );
  expect(signal?.aborted).toBe(true);
  await act(async () =>
    finish?.(Response.json({ items: [summary], total: 1 })),
  );
  expect(screen.queryByText("execution")).not.toBeInTheDocument();
  view.rerender(
    <DatabaseExecutionReceipts runId="run" variant="inline" active />,
  );
  await screen.findByText("execution");
  expect(fetch).toHaveBeenCalledTimes(2);
});

it("失活清除详情选择并保留页码，返回后只读目录；详情Portal与滚动锁随即释放", async () => {
  let finish: ((response: Response) => void) | undefined;
  let detailSignal: AbortSignal | null | undefined;
  const paths: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      paths.push(url);
      if (url.includes("?"))
        return Response.json({ items: [summary], total: 26 });
      detailSignal = options?.signal;
      return new Promise<Response>((resolve) => {
        finish = resolve;
      });
    }),
  );
  const view = render(
    <DatabaseExecutionReceipts runId="run" variant="inline" />,
  );
  fireEvent.click(await screen.findByRole("button", { name: "下一页" }));
  fireEvent.click(await screen.findByRole("button", { name: "读取回执详情" }));
  await screen.findByRole("dialog", { name: "数据库执行回执详情" });
  await waitFor(() => expect(detailSignal).toBeDefined());
  view.rerender(
    <DatabaseExecutionReceipts runId="run" variant="inline" active={false} />,
  );
  expect(detailSignal?.aborted).toBe(true);
  expect(
    screen.queryByRole("dialog", { hidden: true }),
  ).not.toBeInTheDocument();
  expect(document.body.style.overflow).not.toBe("hidden");
  await act(async () => finish?.(Response.json({ ...summary, result: null })));
  view.rerender(<DatabaseExecutionReceipts runId="run" variant="inline" />);
  await screen.findByRole("region", { name: "数据库执行回执目录" });
  expect(screen.getByText("第 2 页")).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(paths).toEqual([
    "/admin/platform/database-executions?run_id=run&offset=0&limit=25",
    "/admin/platform/database-executions?run_id=run&offset=25&limit=25",
    "/admin/platform/database-executions/execution",
    "/admin/platform/database-executions?run_id=run&offset=25&limit=25",
  ]);
});

it.each(["run", "identity", "permission"])(
  "%s变化取消并隔离旧详情，不将旧事实显示给新上下文",
  async (change) => {
    let finish: ((response: Response) => void) | undefined;
    let detailSignal: AbortSignal | null | undefined;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, options?: RequestInit) => {
        if (url.includes("?"))
          return Response.json({
            items: [
              {
                ...summary,
                run_id: url.includes("run_id=other") ? "other" : "run",
              },
            ],
            total: 1,
          });
        detailSignal = options?.signal;
        return new Promise<Response>((resolve) => {
          finish = resolve;
        });
      }),
    );
    const view = render(
      <DatabaseExecutionReceipts runId="run" variant="inline" />,
    );
    fireEvent.click(
      await screen.findByRole("button", { name: "读取回执详情" }),
    );
    await waitFor(() => expect(detailSignal).toBeDefined());
    if (change === "identity") access.user = "other-user";
    if (change === "permission") access.permissions = ["read"];
    view.rerender(
      <DatabaseExecutionReceipts
        runId={change === "run" ? "other" : "run"}
        variant="inline"
      />,
    );
    expect(detailSignal?.aborted).toBe(true);
    expect(
      screen.queryByRole("dialog", { hidden: true }),
    ).not.toBeInTheDocument();
    await act(async () =>
      finish?.(Response.json({ ...summary, result: null })),
    );
    expect(
      screen.queryByText("DATABASE_OUTCOME_UNKNOWN"),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "刷新此回执" }),
    ).not.toBeInTheDocument();
    if (change === "permission") expect(fetch).toHaveBeenCalledTimes(2);
    else await waitFor(() => expect(fetch).toHaveBeenCalledTimes(3));
  },
);

it("目录刷新失败隐藏旧事实，重试仍只GET目录；空目录明确表达无持久记录", async () => {
  let fail = false;
  let empty = false;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (_url: string, options?: RequestInit) => {
      expect(options?.method ?? "GET").toBe("GET");
      if (fail)
        return Response.json(
          { error: { code: "FORBIDDEN", message: "回执读取失败" } },
          { status: 403 },
        );
      return Response.json({
        items: empty ? [] : [summary],
        total: empty ? 0 : 1,
      });
    }),
  );
  render(<DatabaseExecutionReceipts runId="run" variant="inline" />);
  await screen.findByText("execution");
  fail = true;
  fireEvent.click(screen.getByRole("button", { name: "刷新回执目录" }));
  expect(screen.queryByText("execution")).not.toBeInTheDocument();
  await screen.findByText(/回执读取失败/);
  expect(screen.queryByText("execution")).not.toBeInTheDocument();
  fail = false;
  empty = true;
  fireEvent.click(screen.getByRole("button", { name: "重试" }));
  await screen.findByText("暂无数据库执行回执");
  expect(
    screen.queryByRole("button", { name: "读取回执详情" }),
  ).not.toBeInTheDocument();
  expect(fetch).toHaveBeenCalledTimes(3);
});

it("聊天辅助入口复用目录/独立详情，关闭详情回目录；隐藏聊天活动Scope取消旧读取", async () => {
  let finish: ((response: Response) => void) | undefined;
  let detailRequests = 0;
  let detailSignal: AbortSignal | null | undefined;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      expect(options?.method ?? "GET").toBe("GET");
      if (url.includes("?"))
        return Response.json({ items: [summary], total: 1 });
      detailSignal = options?.signal;
      detailRequests += 1;
      if (detailRequests > 1)
        return new Promise<Response>((resolve) => {
          finish = resolve;
        });
      return Response.json({ ...summary, result: null });
    }),
  );
  const content = (active: boolean) => (
    <OverlayActivityScope active={active}>
      <DatabaseExecutionReceipts runId="run" />
    </OverlayActivityScope>
  );
  const view = render(content(true));
  expect(fetch).not.toHaveBeenCalled();
  await open();
  const detail = await screen.findByRole("dialog", {
    name: "数据库执行回执详情",
  });
  await within(detail).findByText("DATABASE_OUTCOME_UNKNOWN");
  fireEvent.click(within(detail).getByRole("button", { name: "关闭侧栏" }));
  expect(
    screen.getByRole("dialog", { name: "数据库执行回执核验" }),
  ).toBeInTheDocument();
  expect(
    screen.getByRole("region", { name: "数据库执行回执目录" }),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "读取回执详情" }));
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(3));
  view.rerender(content(false));
  expect(detailSignal?.aborted).toBe(true);
  expect(
    screen.queryByRole("dialog", { hidden: true }),
  ).not.toBeInTheDocument();
  await act(async () => finish?.(Response.json({ ...summary, result: null })));
  expect(
    screen.queryByText("DATABASE_OUTCOME_UNKNOWN"),
  ).not.toBeInTheDocument();
  view.rerender(content(true));
  await screen.findByRole("region", { name: "数据库执行回执目录" });
  expect(
    screen.queryByRole("dialog", { name: "数据库执行回执详情" }),
  ).not.toBeInTheDocument();
  expect(fetch).toHaveBeenCalledTimes(4);
});

it("详情结果行在本地分页，不为结果页重读正文或逐条预取其他回执", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      url.includes("?")
        ? Response.json({
            items: [summary, { ...summary, execution_id: "unselected" }],
            total: 2,
          })
        : Response.json({
            ...summary,
            completion_state: "completed",
            result: {
              execution_id: "execution",
              result_kind: "rows",
              completion_state: "completed",
              columns: [{ name: "id", type: "INTEGER" }],
              rows: Array.from({ length: 26 }, (_, id) => ({ id })),
              connection_revision: 3,
              captured_at: summary.created_at,
              evidence_ref: "receipt:execution",
            },
          }),
    ),
  );
  render(<DatabaseExecutionReceipts runId="run" variant="inline" />);
  const buttons = await screen.findAllByRole("button", {
    name: "读取回执详情",
  });
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.click(buttons[0]);
  const detail = await screen.findByRole("dialog", {
    name: "数据库执行回执详情",
  });
  await within(detail).findByRole("region", { name: "数据库返回行" });
  fireEvent.click(within(detail).getByRole("button", { name: "下一页" }));
  expect(within(detail).getByRole("cell", { name: "25" })).toBeInTheDocument();
  expect(
    within(detail).queryByRole("cell", { name: "0" }),
  ).not.toBeInTheDocument();
  expect(fetch).toHaveBeenCalledTimes(2);
});
