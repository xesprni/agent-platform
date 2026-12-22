import { agentMessagePageFixture } from "../../test-support/agentMessagePage";
/** 当前会话通过精确编号读取；目录翻页不会改写会话输入模式、草稿和运行订阅。 */
import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { chooseSelect, readSelectedValue } from "../../test-support/select";
import { AgentChat } from "./AgentChat";
import { usePinnedThread } from "./usePinnedThread";

const mocks = vi.hoisted(() => ({
  stream: vi.fn(() => ({ events: [], error: "", connected: true })),
}));
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "u", tenant_id: "t" }, can: () => true }),
}));
vi.mock("./useAgentEvents", () => ({ useAgentEvents: mocks.stream }));
vi.mock("./AgentThreadPurge", () => ({ AgentThreadPurge: () => null }));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  sessionStorage.clear();
  mocks.stream.mockClear();
});

it("会话离页和缩容后保留当前线程、JSON和文本草稿、固定修订与同一SSE运行", async () => {
  let activeRun: string | null = null;
  const requests: URL[] = [];
  const thread = () => ({
    id: "selected",
    profile_id: "profile",
    title: "当前会话",
    active_run_id: activeRun,
    profile_revision: 2,
    input_mode: "json",
  });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      const url = new URL(input, "http://localhost");
      requests.push(url);
      if (url.pathname.endsWith("/versions/2"))
        return Response.json({
          revision: 2,
          published: true,
          config: { prompt: { input_mode: "json" }, memory: { enabled: true } },
        });
      if (url.pathname === "/admin/riskcenter/agent-threads") {
        if (url.searchParams.has("thread_id"))
          return Response.json({ items: [thread()], total: 1 });
        const away =
          Number(url.searchParams.get("offset")) > 0 ||
          url.searchParams.get("limit") === "10";
        return Response.json({
          items: away
            ? [
                {
                  id: "other",
                  profile_id: "profile",
                  title: "其他会话",
                  active_run_id: null,
                },
              ]
            : [thread()],
          total: 80,
        });
      }
      if (new URL(url, "http://localhost").pathname.endsWith("/messages/page"))
        return Response.json(
          agentMessagePageFixture({ items: [], total: 0 }, url),
        );
      if (
        url.pathname.endsWith("/messages") ||
        url.pathname.endsWith("/steering") ||
        url.pathname.endsWith("/versions")
      )
        return Response.json({ items: [], total: 0 });
      if (url.pathname.includes("/agent-runs/"))
        return Response.json({
          id: "run",
          status: "RUNNING",
          writer_stopped: false,
        });
      throw new Error(`未声明测试请求 ${url.pathname}`);
    }),
  );
  render(<AgentChat profileId="profile" revision={2} />);
  await chooseSelect("会话", "当前会话");
  const text = await screen.findByLabelText("附加说明（可选）");
  const json = screen.getByLabelText("结构化 JSON 输入");
  await waitFor(() => expect(text).toBeEnabled());
  fireEvent.change(text, { target: { value: "未发送的说明" } });
  fireEvent.change(json, { target: { value: '{"待审核":true}' } });
  activeRun = "run";
  fireEvent.click(screen.getByRole("button", { name: "刷新持久消息" }));
  await screen.findByText("运行中");
  expect(mocks.stream).toHaveBeenLastCalledWith("run", 0);
  fireEvent.click(screen.getByRole("button", { name: "会话与设置" }));
  const dialog = screen.getByRole("dialog", { name: "会话与设置" });
  const settings = within(dialog);
  const exactReads = () =>
    requests.filter((url) => url.searchParams.get("thread_id") === "selected")
      .length;
  const count = exactReads();
  fireEvent.click(settings.getAllByRole("button", { name: "下一页" })[0]);
  await waitFor(() =>
    expect(
      requests.some((url) => url.searchParams.get("offset") === "25"),
    ).toBe(true),
  );
  await chooseSelect(
    settings.getAllByRole("combobox", { name: "每页条数" })[0],
    "10 条/页",
  );
  await waitFor(() =>
    expect(
      requests.some(
        (url) =>
          url.searchParams.get("limit") === "10" &&
          url.searchParams.get("offset") === "0",
      ),
    ).toBe(true),
  );
  expect(exactReads()).toBe(count);
  expect(mocks.stream).toHaveBeenLastCalledWith("run", 0);
  expect(dialog).toHaveAccessibleDescription(/固定配置 r2 · 活动运行占用中/);
  fireEvent.click(settings.getByRole("button", { name: "关闭侧栏" }));
  expect(readSelectedValue("会话")).toBe("selected");
  expect(screen.getByRole("combobox", { name: "会话" })).toHaveTextContent(
    "当前会话",
  );
  expect(screen.getByLabelText("纠正消息")).toBe(text);
  expect(screen.getByLabelText("结构化 JSON 输入")).toBe(json);
  expect(json).not.toBeVisible();
  expect(text).toHaveValue("未发送的说明");
  expect(json).toHaveValue('{"待审核":true}');
  activeRun = null;
  fireEvent.click(screen.getByRole("button", { name: "刷新持久消息" }));
  await waitFor(() => expect(json).toBeVisible());
  expect(screen.getByLabelText("附加说明（可选）")).toBe(text);
  expect(screen.getByLabelText("结构化 JSON 输入")).toBe(json);
  expect(json).toHaveValue('{"待审核":true}');
  expect(
    requests
      .filter((url) => url.searchParams.get("thread_id") === "selected")
      .every(
        (url) =>
          url.searchParams.get("profile_id") === "profile" &&
          url.searchParams.get("limit") === "1",
      ),
  ).toBe(true);
});

it.each([
  {
    id: "wrong",
    profile_id: "profile",
    policy_context: { policy_id: "policy", change_id: "change" },
  },
  {
    id: "selected",
    profile_id: "wrong-profile",
    policy_context: { policy_id: "policy", change_id: "change" },
  },
  {
    id: "selected",
    profile_id: "profile",
    policy_context: { policy_id: "policy", change_id: "wrong-change" },
  },
  null,
])(
  "精确读取只接纳相同线程、Profile与候选，错误或空结果保持未知：%j",
  async (item) => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        Response.json({
          items: item
            ? [
                {
                  ...item,
                  title: "不能替代当前会话",
                  active_run_id: "other-run",
                },
              ]
            : [],
          total: item ? 1 : 0,
        }),
      ),
    );
    const { result } = renderHook(() =>
      usePinnedThread({
        scopeKey: "tenant:user",
        threadId: "selected",
        profileId: "profile",
        policyId: "policy",
        changeId: "change",
      }),
    );
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.thread).toBeUndefined();
  },
);

it("身份范围切换中止旧精确请求，迟到结果不会恢复旧运行", async () => {
  let complete: (response: Response) => void = () => undefined;
  const pending = new Promise<Response>((resolve) => {
    complete = resolve;
  });
  let oldSignal: AbortSignal | null | undefined;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      if (input.includes("thread_id=old")) {
        oldSignal = options?.signal;
        return pending;
      }
      return Response.json({
        items: [
          {
            id: "new",
            profile_id: "profile",
            title: "新身份会话",
            active_run_id: null,
          },
        ],
        total: 1,
      });
    }),
  );
  const { result, rerender } = renderHook(
    ({ scopeKey, threadId }) =>
      usePinnedThread({ scopeKey, threadId, profileId: "profile" }),
    { initialProps: { scopeKey: "old-user", threadId: "old" } },
  );
  rerender({ scopeKey: "new-user", threadId: "new" });
  await waitFor(() => expect(result.current.thread?.id).toBe("new"));
  expect(oldSignal?.aborted).toBe(true);
  await act(async () =>
    complete(
      Response.json({
        items: [
          {
            id: "old",
            profile_id: "profile",
            title: "迟到旧会话",
            active_run_id: "old-run",
          },
        ],
        total: 1,
      }),
    ),
  );
  expect(result.current.thread?.id).toBe("new");
});

it("超过100条会话首次直接展示最新页，显式向上加载历史保留最新正文", async () => {
  sessionStorage.setItem("agent-platform.agent-thread:t:u:profile", "long-thread");
  const urls: URL[] = [];
  const thread = {
    id: "long-thread",
    profile_id: "profile",
    title: "长会话",
    active_run_id: null,
    latest_run_id: null,
    profile_revision: 1,
    input_mode: "text",
  };
  const items = (start: number, end: number) =>
    Array.from({ length: end - start + 1 }, (_, index) => ({
      id: `message-${start + index}`,
      run_id: "run",
      role: "user",
      content: `持久消息${start + index}`,
      created_at: "2026-10-30T00:00:00Z",
    }));
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      const url = new URL(input, "http://localhost");
      urls.push(url);
      if (url.pathname.endsWith("/messages/page")) {
        const older = url.searchParams.get("before") === "message-121";
        return Response.json({
          items: older ? items(21, 120) : items(121, 220),
          total: 220,
          has_more: true,
          before_cursor: older ? "message-21" : "message-121",
        });
      }
      if (url.pathname === "/admin/riskcenter/agent-threads")
        return Response.json({ items: [thread], total: 1 });
      if (url.pathname.endsWith("/versions/1"))
        return Response.json({
          revision: 1,
          published: true,
          config: { prompt: { input_mode: "text" }, memory: { enabled: true } },
        });
      if (url.pathname.endsWith("/versions"))
        return Response.json({ items: [], total: 0 });
      if (url.pathname === "/admin/riskcenter/agents/profile")
        return Response.json({ active_revision: 1 });
      throw new Error(`未声明长会话请求 ${url}`);
    }),
  );
  render(<AgentChat profileId="profile" revision={1} />);
  await screen.findByText("持久消息220");
  expect(screen.queryByText("持久消息120")).not.toBeInTheDocument();
  const reads = () =>
    urls.filter((url) => url.pathname.endsWith("/messages/page"));
  expect(reads()).toHaveLength(1);
  expect(reads()[0].searchParams.has("offset")).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "加载更早消息" }));
  await screen.findByText("持久消息21");
  expect(screen.getByText("持久消息220")).toBeInTheDocument();
  expect(screen.getByText("已加载 200 条，共 220 条")).toBeInTheDocument();
  expect(reads()).toHaveLength(2);
  expect(reads()[1].searchParams.get("before")).toBe("message-121");
});
