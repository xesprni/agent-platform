import { agentMessagePageFixture } from "../../test-support/agentMessagePage";
import {
  chooseSelect,
  findSelectOption,
  readSelectedValue,
} from "../../test-support/select";
/** 恢复已有会话依赖服务端占用与停写状态，不能用本地新建 run 替代。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { AgentChat } from "./AgentChat";
import type { AgentEvent } from "./types";
import type { components } from "../../api/generated/openapi";
const mocks = vi.hoisted(() => ({
  permissions: ["read", "execute", "edit"],
  stream: vi.fn<
    (
      runId: string,
      refreshKey?: number,
    ) => {
      events: AgentEvent[];
      error: string;
      connected: boolean;
    }
  >(() => ({ events: [], error: "", connected: false })),
}));
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "user", tenant_id: "tenant" },
    can: (permission: string) => mocks.permissions.includes(permission),
  }),
}));
vi.mock("./useAgentEvents", () => ({ useAgentEvents: mocks.stream }));
let runStatus: string;
let writerStopped: boolean;
let activeId: string | null;
let latestId: string | null;
let pendingApproval: components["schemas"]["PendingAgentApproval"] | undefined;
let revisionModes: Record<number, "text" | "json">;
const requests: { path: string; method: string; body?: string }[] = [];
beforeEach(() => {
  sessionStorage.clear();
  mocks.permissions = ["read", "execute", "edit"];
  mocks.stream.mockReset();
  mocks.stream.mockReturnValue({ events: [], error: "", connected: false });
  runStatus = "WAITING_APPROVAL";
  writerStopped = true;
  activeId = "run-existing";
  latestId = null;
  pendingApproval = {
    attempt: 2,
    actions: [
      {
        name: "lists_create",
        description: "创建名单",
        args: { name: "提现黑名单" },
      },
    ],
  };
  revisionModes = { 1: "text", 2: "text" };
  requests.length = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      const path = String(input).replace("/admin/riskcenter", "");
      requests.push({
        path,
        method: options?.method || "GET",
        body: typeof options?.body === "string" ? options.body : undefined,
      });
      if (path === "/agents/profile")
        return Response.json({ active_revision: 1 });
      if (/^\/agents\/profile\/versions\/\d+$/.test(path))
        return Response.json({
          revision: Number(path.split("/").at(-1)),
          published: true,
          config: {
            prompt: {
              input_mode: revisionModes[Number(path.split("/").at(-1))],
            },
            memory: { enabled: true },
          },
        });
      if (path.split("?")[0].endsWith("/versions"))
        return Response.json({ items: [], total: 0 });
      if (path.startsWith("/agent-threads?"))
        return Response.json({
          items: [
            {
              id: "thread-a",
              profile_id: "profile",
              title: "等待中的会话",
              profile_revision: 1,
              input_mode: "text",
              active_run_id: activeId,
              latest_run_id: latestId,
            },
            {
              id: "thread-b",
              profile_id: "profile",
              title: "空闲会话",
              profile_revision: 1,
              input_mode: "text",
              active_run_id: null,
              latest_run_id: null,
            },
          ],
          total: 2,
        });
      if (path.endsWith("/purge"))
        return Response.json({
          thread_id: path.split("/")[2],
          state: "ACTIVE",
          phase: null,
          requested_at: null,
          completed_at: null,
          error_code: null,
          retains_business_evidence: true,
        });
      if (path.endsWith("/steering"))
        return Response.json({ items: [], total: 0 });
      if (new URL(path, "http://localhost").pathname.endsWith("/messages/page"))
        return Response.json(
          agentMessagePageFixture({ items: [], total: 0 }, path),
        );
      if (path.endsWith("/resume")) runStatus = "QUEUED";
      if (path.endsWith("/cancel")) {
        runStatus = "CANCELLED";
        if (writerStopped) activeId = null;
      }
      if (path.startsWith("/agent-runs/"))
        return Response.json({
          id: "run-existing",
          profile_revision: 1,
          status: runStatus,
          pending_approval:
            runStatus === "WAITING_APPROVAL" ? pendingApproval : undefined,
          writer_stopped: writerStopped,
          error:
            runStatus === "FAILED"
              ? { code: "DATABASE_ACCESS_DENIED", message: "数据库连接未绑定" }
              : null,
        });
      throw new Error(`未声明测试请求 ${path}`);
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
async function selectExisting() {
  await findSelectOption("会话", "等待中的会话");
  await chooseSelect(screen.getByLabelText("会话"), "等待中的会话");
  await screen.findByText("待人工确认");
}
function approvalRequests() {
  return requests.filter(
    ({ path, method }) =>
      path === "/agent-runs/run-existing/resume" && method === "POST",
  );
}
it("重新打开会话后直接在消息区确认当前操作，一次点击恢复运行", async () => {
  const view = render(<AgentChat profileId="profile" revision={2} />);
  await selectExisting();
  expect(screen.getByRole("button", { name: "发送" })).toBeDisabled();
  expect(mocks.stream).toHaveBeenCalledWith("run-existing", 0);
  expect(
    requests.some((item) => item.path === "/agent-runs/run-existing"),
  ).toBe(true);
  view.unmount();
  render(<AgentChat profileId="profile" revision={2} />);
  await screen.findByText("待人工确认");
  expect(readSelectedValue(screen.getByLabelText("会话"))).toBe("thread-a");
  const card = await screen.findByRole("region", { name: "等待人工确认" });
  expect(card.closest(".messages")).toBeInTheDocument();
  expect(card).toHaveTextContent("创建名单");
  expect(card).toHaveTextContent("提现黑名单");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "查看待确认操作" }));
  expect(card).toHaveFocus();
  fireEvent.click(within(card).getByRole("button", { name: "确认执行" }));
  await screen.findByText("排队中");
  expect(approvalRequests()).toHaveLength(1);
  expect(JSON.parse(approvalRequests()[0].body ?? "{}")).toEqual({
    decision: "approve",
    expected_attempt: 2,
  });
  expect(
    screen.queryByRole("button", { name: "确认执行" }),
  ).not.toBeInTheDocument();
});
it("一批待审操作都在卡片中显示，全部拒绝只提交一次当前批次的决定", async () => {
  pendingApproval = {
    attempt: 3,
    actions: [
      {
        name: "write_file",
        args: { file_path: "/分析.md" },
        description: null,
      },
      { name: "edit_file", args: { file_path: "/名单.md" } },
    ],
  };
  render(<AgentChat profileId="profile" revision={1} />);
  await selectExisting();
  const card = await screen.findByRole("region", { name: "等待人工确认" });
  expect(card).toHaveTextContent("write_file");
  expect(card).toHaveTextContent("edit_file");
  expect(within(card).getByRole("button", { name: "全部确认" })).toBeEnabled();
  fireEvent.click(within(card).getByRole("button", { name: "全部拒绝" }));
  await screen.findByText("排队中");
  expect(approvalRequests()).toHaveLength(1);
  expect(JSON.parse(approvalRequests()[0].body ?? "{}")).toEqual({
    decision: "reject",
    expected_attempt: 3,
  });
});
it("旧运行没有动作明细时仍可直接拒绝，恢复请求兼容原有协议", async () => {
  pendingApproval = undefined;
  render(<AgentChat profileId="profile" revision={1} />);
  await selectExisting();
  const card = await screen.findByRole("region", { name: "等待人工确认" });
  fireEvent.click(within(card).getByRole("button", { name: "拒绝执行" }));
  await screen.findByText("排队中");
  expect(approvalRequests()).toHaveLength(1);
  expect(JSON.parse(approvalRequests()[0].body ?? "{}")).toEqual({
    decision: "reject",
  });
});
it("旧批次决定冲突后只刷新同一运行的最新操作，由用户重新决定", async () => {
  const original = fetch;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      if (url.endsWith("/resume") && pendingApproval?.attempt === 2) {
        requests.push({
          path: "/agent-runs/run-existing/resume",
          method: "POST",
          body: String(options?.body),
        });
        pendingApproval = {
          attempt: 3,
          actions: [{ name: "rules_publish", args: { change_id: "change-3" } }],
        };
        return Response.json(
          {
            error: {
              code: "APPROVAL_ATTEMPT_CONFLICT",
              message: "待确认操作已变更",
            },
          },
          { status: 409 },
        );
      }
      return original(url, options);
    }),
  );
  render(<AgentChat profileId="profile" revision={1} />);
  await selectExisting();
  const first = await screen.findByRole("region", { name: "等待人工确认" });
  fireEvent.click(within(first).getByRole("button", { name: "确认执行" }));
  const refresh = await within(first).findByRole("button", {
    name: "刷新状态",
  });
  expect(
    within(first).queryByRole("button", { name: "确认执行" }),
  ).not.toBeInTheDocument();
  fireEvent.click(refresh);
  await screen.findByText("rules_publish");
  const next = screen.getByRole("region", { name: "等待人工确认" });
  expect(next).not.toHaveTextContent("提现黑名单");
  expect(approvalRequests()).toHaveLength(1);
  fireEvent.click(within(next).getByRole("button", { name: "拒绝执行" }));
  await screen.findByText("排队中");
  expect(
    approvalRequests().map(({ body }) => JSON.parse(body ?? "{}")),
  ).toEqual([
    { decision: "approve", expected_attempt: 2 },
    { decision: "reject", expected_attempt: 3 },
  ]);
});
it.each(["恢复回执", "运行重读"])(
  "%s断开后只刷新状态，不重复提交人工决定",
  async (failure) => {
    const original = fetch;
    let failed = false;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, options?: RequestInit) => {
        const response = await original(url, options);
        const isFailurePoint =
          failure === "恢复回执"
            ? url.endsWith("/resume")
            : runStatus === "QUEUED" &&
              url.endsWith("/agent-runs/run-existing");
        if (!failed && isFailurePoint) {
          failed = true;
          throw new TypeError("Failed to fetch");
        }
        return response;
      }),
    );
    render(<AgentChat profileId="profile" revision={1} />);
    await selectExisting();
    const card = await screen.findByRole("region", { name: "等待人工确认" });
    const confirm = within(card).getByRole("button", { name: "确认执行" });
    fireEvent.click(confirm);
    fireEvent.click(confirm);
    const refresh = await screen.findByRole("button", { name: "刷新状态" });
    expect(approvalRequests()).toHaveLength(1);
    fireEvent.click(refresh);
    await screen.findByText("排队中");
    expect(approvalRequests()).toHaveLength(1);
  },
);
it("切换会话移除旧操作，返回后可通过专用路由取消等待运行", async () => {
  render(<AgentChat profileId="profile" revision={1} />);
  await selectExisting();
  await chooseSelect(screen.getByLabelText("会话"), /^(空闲会话|当前会话)$/);
  await waitFor(() =>
    expect(
      screen.queryByRole("button", { name: "停止" }),
    ).not.toBeInTheDocument(),
  );
  expect(screen.getByRole("button", { name: "发送" })).toBeEnabled();
  expect(
    screen.queryByRole("region", { name: "等待人工确认" }),
  ).not.toBeInTheDocument();
  await selectExisting();
  fireEvent.click(screen.getByRole("button", { name: "停止" }));
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "发送" })).toBeEnabled(),
  );
  expect(requests).toContainEqual(
    expect.objectContaining({
      path: "/agent-runs/run-existing/cancel",
      method: "POST",
    }),
  );
});
it("未确认停写禁止恢复；只读账号不显示取消与恢复操作", async () => {
  writerStopped = false;
  const view = render(<AgentChat profileId="profile" revision={1} />);
  await selectExisting();
  expect(screen.getByRole("button", { name: "确认执行" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "拒绝执行" })).toBeDisabled();
  view.unmount();
  writerStopped = true;
  mocks.permissions = ["read"];
  render(<AgentChat profileId="profile" revision={1} />);
  await screen.findByText("待人工确认");
  expect(
    screen.queryByRole("button", { name: "停止" }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "确认执行" }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "拒绝执行" }),
  ).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "发送" })).toBeDisabled();
});
it("SSE 结束后仍在停写的运行自动同步释放，恢复发送且刷新持久消息", async () => {
  runStatus = "SUCCEEDED";
  writerStopped = false;
  render(<AgentChat profileId="profile" revision={1} />);
  await findSelectOption("会话", "等待中的会话");
  await chooseSelect(screen.getByLabelText("会话"), "等待中的会话");
  await screen.findByText("成功");
  expect(screen.getByRole("button", { name: "发送" })).toBeDisabled();
  const priorMessageReads = requests.filter((request) =>
    new URL(request.path, "http://localhost").pathname.endsWith(
      "/messages/page",
    ),
  ).length;
  // 模拟 worker.finally 在 SSE 终态之后提交停写确认并释放会话。
  writerStopped = true;
  activeId = null;
  await waitFor(
    () => expect(screen.getByRole("button", { name: "发送" })).toBeEnabled(),
    { timeout: 2500 },
  );
  expect(
    requests.filter((request) =>
      new URL(request.path, "http://localhost").pathname.endsWith(
        "/messages/page",
      ),
    ).length,
  ).toBeGreaterThan(priorMessageReads);
  expect(screen.getByText("当前无活动运行")).toBeInTheDocument();
});

it("终态和占用释放相邻到达后仍可展开最近调用链，历史展示不占用会话", async () => {
  runStatus = "RUNNING";
  writerStopped = false;
  let events: AgentEvent[] = [
    {
      id: "run-existing:1",
      sequence: 1,
      type: "model.attempt.started",
      payload: { call_index: 1 },
    },
  ];
  mocks.stream.mockImplementation((runId) => ({
    events: runId === "run-existing" ? events : [],
    error: "",
    connected: Boolean(runId),
  }));
  const view = render(<AgentChat profileId="profile" revision={1} />);
  await findSelectOption("会话", "等待中的会话");
  await chooseSelect("会话", "等待中的会话");
  await screen.findAllByText("第1次模型请求");
  events = [
    ...events,
    {
      id: "run-existing:2",
      sequence: 2,
      type: "model.attempt.completed",
      payload: { call_index: 1, elapsed_seconds: 0.2 },
    },
    {
      id: "run-existing:3",
      sequence: 3,
      type: "run.status",
      payload: { id: "run-existing", status: "SUCCEEDED" },
    },
  ];
  runStatus = "SUCCEEDED";
  writerStopped = true;
  activeId = null;
  view.rerender(<AgentChat profileId="profile" revision={1} />);
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "发送" })).toBeEnabled(),
  );
  expect(mocks.stream).toHaveBeenLastCalledWith("run-existing", 0);
  expect(screen.getByText("运行已完成")).toBeInTheDocument();
  expect(screen.queryByText("进行中")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /完整调用链/ }));
  expect(screen.getByRole("list", { name: "完整调用步骤" })).toBeVisible();
  await chooseSelect("会话", /^(空闲会话|当前会话)$/);
  expect(
    screen.queryByRole("region", { name: "响应调用链" }),
  ).not.toBeInTheDocument();
  expect(mocks.stream).toHaveBeenLastCalledWith("", 0);
});

it("会话辅助层保留未发送消息，切会话需明确放弃并报告dirty", async () => {
  activeId = null;
  const dirty = vi.fn();
  render(
    <AgentChat
      profileId="profile"
      revision={1}
      onDirtyChange={dirty}
      initialMode="published"
    />,
  );
  await findSelectOption("会话", "空闲会话");
  await chooseSelect(screen.getByLabelText("会话"), /^(空闲会话|当前会话)$/);
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "发送" })).toBeEnabled(),
  );
  fireEvent.change(screen.getByLabelText("消息"), {
    target: { value: "尚未发送的分析" },
  });
  await waitFor(() => expect(dirty).toHaveBeenLastCalledWith(true));
  fireEvent.click(screen.getByRole("button", { name: "会话与设置" }));
  fireEvent.click(screen.getByRole("button", { name: "会话配置：固定 r1" }));
  expect(
    screen.getByRole("dialog", { name: "会话采用配置" }),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  expect(screen.getByLabelText("消息")).toHaveValue("尚未发送的分析");
  await chooseSelect(screen.getByLabelText("会话"), "等待中的会话");
  fireEvent.click(await screen.findByRole("button", { name: "继续编写" }));
  expect(readSelectedValue(screen.getByLabelText("会话"))).toBe("thread-b");
  expect(screen.getByLabelText("消息")).toHaveValue("尚未发送的分析");
  await chooseSelect(screen.getByLabelText("会话"), "等待中的会话");
  fireEvent.click(screen.getByRole("button", { name: "放弃消息并切换" }));
  await waitFor(() =>
    expect(readSelectedValue(screen.getByLabelText("会话"))).toBe("thread-a"),
  );
  expect(screen.getByLabelText("消息")).toHaveValue("");
  expect(dirty).toHaveBeenLastCalledWith(false);
});

it("新建只切到空白编写器；放弃确认与取消均不提前创建会话", async () => {
  activeId = null;
  render(
    <AgentChat profileId="profile" revision={1} initialMode="published" />,
  );
  await chooseSelect("会话", "空闲会话");
  fireEvent.change(screen.getByLabelText("消息"), {
    target: { value: "保留当前内容" },
  });
  fireEvent.click(screen.getByRole("button", { name: "新建会话" }));
  fireEvent.click(screen.getByRole("button", { name: "继续编写" }));
  expect(screen.getByLabelText("消息")).toHaveValue("保留当前内容");
  fireEvent.click(screen.getByRole("button", { name: "新建会话" }));
  fireEvent.click(screen.getByRole("button", { name: "放弃消息并切换" }));
  await waitFor(() =>
    expect(readSelectedValue(screen.getByLabelText("会话"))).toBe(""),
  );
  expect(screen.getByLabelText("消息")).toHaveValue("");
  expect(requests.filter((request) => request.method === "POST")).toHaveLength(
    0,
  );
});

it.each(["json", "text"] as const)(
  "采用%s新配置保留原消息与JSON；不兼容输入继续保稿并重新校验",
  async (nextMode) => {
    activeId = null;
    revisionModes = { 1: "json", 2: nextMode };
    let revision = 1;
    const original = fetch;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: string, options?: RequestInit) => {
        if (input.includes("/agent-threads?"))
          return Response.json({
            items: [
              {
                id: "thread-b",
                profile_id: "profile",
                title: "当前会话",
                active_run_id: null,
                latest_run_id: null,
                profile_revision: revision,
                input_mode: revision === 1 ? "json" : nextMode,
              },
            ],
            total: 1,
          });
        if (input.includes("/versions?"))
          return Response.json({
            items: [{ revision: 2, published: true }],
            total: 1,
          });
        if (input.endsWith("/profile-revision") && options?.method === "POST") {
          revision = 2;
          return Response.json({ id: "thread-b" });
        }
        if (input.endsWith("/messages") && options?.method === "POST") {
          requests.push({
            path: "/agent-threads/thread-b/messages",
            method: "POST",
            body: String(options.body),
          });
          return Response.json(
            { error: { code: "INVALID_INPUT", message: "新版本输入不兼容" } },
            { status: 400 },
          );
        }
        return original(input, options);
      }),
    );
    const dirty = vi.fn();
    render(
      <AgentChat
        profileId="profile"
        revision={2}
        initialMode="published"
        onDirtyChange={dirty}
      />,
    );
    await findSelectOption("会话", "当前会话");
    await chooseSelect(screen.getByLabelText("会话"), /^(空闲会话|当前会话)$/);
    const content = await screen.findByLabelText("附加说明（可选）");
    fireEvent.change(content, { target: { value: "原始说明" } });
    fireEvent.change(screen.getByLabelText("结构化 JSON 输入"), {
      target: { value: '{"old_field":"保留字段"}' },
    });
    fireEvent.click(screen.getByRole("button", { name: "会话与设置" }));
    fireEvent.click(screen.getByRole("button", { name: "会话配置：固定 r1" }));
    await findSelectOption("采用已发布修订", "r2");
    await chooseSelect(
      screen.getByLabelText("采用已发布修订"),
      /^r2(?: ·|（|$)/,
    );
    fireEvent.change(screen.getByLabelText("采用原因"), {
      target: { value: "显式采用新版本" },
    });
    fireEvent.click(screen.getByRole("button", { name: "采用所选配置" }));
    fireEvent.click(screen.getByRole("button", { name: "确认采用" }));
    await screen.findByRole("button", { name: "会话配置：固定 r2" });
    fireEvent.click(screen.getByRole("button", { name: "关闭侧栏" }));
    expect(
      screen.getByLabelText(nextMode === "json" ? "附加说明（可选）" : "消息"),
    ).toBe(content);
    expect(content).toHaveValue("原始说明");
    expect(screen.getByLabelText("结构化 JSON 输入")).toHaveValue(
      '{"old_field":"保留字段"}',
    );
    expect(dirty).toHaveBeenLastCalledWith(true);
    if (nextMode === "text") {
      expect(screen.getByText(/当前会话配置改为文本输入/)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "发送" })).toBeDisabled();
      expect(
        requests.filter((request) => request.method === "POST"),
      ).toHaveLength(0);
    } else {
      fireEvent.click(screen.getByRole("button", { name: "发送" }));
      await screen.findByText(/新版本输入不兼容/);
      expect(
        JSON.parse(
          requests.filter((request) => request.method === "POST").at(-1)
            ?.body ?? "{}",
        ),
      ).toMatchObject({
        structured_input: { old_field: "保留字段" },
      });
      expect(screen.getByLabelText("结构化 JSON 输入")).toHaveValue(
        '{"old_field":"保留字段"}',
      );
    }
  },
);

it("会话采用与清理表单也汇报dirty；关闭后解除自身状态", async () => {
  activeId = null;
  const dirty = vi.fn();
  render(
    <AgentChat
      profileId="profile"
      revision={1}
      initialMode="published"
      onDirtyChange={dirty}
    />,
  );
  await findSelectOption("会话", "空闲会话");
  await chooseSelect(screen.getByLabelText("会话"), /^(空闲会话|当前会话)$/);
  const settingsTrigger = screen.getByRole("button", { name: "会话与设置" });
  fireEvent.click(settingsTrigger);
  fireEvent.click(
    await screen.findByRole("button", { name: "会话配置：固定 r1" }),
  );
  fireEvent.change(screen.getByLabelText("采用原因"), {
    target: { value: "待确认原因" },
  });
  await waitFor(() => expect(dirty).toHaveBeenLastCalledWith(true));
  expect(settingsTrigger).toHaveAccessibleDescription(/设置草稿未提交/);
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  fireEvent.click(screen.getByRole("button", { name: "放弃修改并关闭" }));
  await waitFor(() => expect(dirty).toHaveBeenLastCalledWith(false));
  fireEvent.click(screen.getByRole("button", { name: "会话状态清理" }));
  fireEvent.change(await screen.findByLabelText("清理原因（至少 5 字）"), {
    target: { value: "待提交清理原因" },
  });
  await waitFor(() => expect(dirty).toHaveBeenLastCalledWith(true));
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(screen.getByLabelText("清理原因（至少 5 字）")).toHaveValue(
    "待提交清理原因",
  );
});

it("低频设置默认收起仍可选择会话和读消息；展开往返保留JSON、调试选择与单份辅助实例", async () => {
  activeId = null;
  revisionModes[2] = "json";
  const original = fetch;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      if (input.includes("/agent-threads?"))
        return Response.json({
          items: [
            {
              id: "thread-b",
              profile_id: "profile",
              title: "当前协作会话",
              active_run_id: null,
              latest_run_id: null,
              profile_revision: 2,
              input_mode: "json",
            },
          ],
          total: 1,
        });
      if (
        new URL(input, "http://localhost").pathname.endsWith("/messages/page")
      )
        return Response.json(
          agentMessagePageFixture(
            {
              items: [
                { id: "saved", role: "assistant", content: "已有分析消息" },
              ],
              total: 1,
            },
            input,
          ),
        );
      return original(input, options);
    }),
  );
  const dirty = vi.fn();
  render(<AgentChat profileId="profile" revision={2} onDirtyChange={dirty} />);
  const settings = screen.getByRole("button", { name: "会话与设置" });
  expect(settings).toHaveAttribute("aria-expanded", "false");
  expect(screen.getByRole("combobox", { name: "会话" })).toBeVisible();
  expect(screen.getByRole("button", { name: "新建会话" })).toBeVisible();
  await chooseSelect("会话", "当前协作会话");
  expect(await screen.findByText("已有分析消息")).toBeVisible();
  expect(settings).toHaveAccessibleDescription("固定配置 r2 · 当前无活动运行");
  expect(
    screen.queryByRole("checkbox", { name: "固定调试修订 r2" }),
  ).not.toBeInTheDocument();
  const content = screen.getByLabelText("附加说明（可选）");
  const json = screen.getByLabelText("结构化 JSON 输入");
  fireEvent.change(content, { target: { value: "未发送说明" } });
  fireEvent.change(json, { target: { value: '{"decision":"未应用"}' } });
  await waitFor(() => expect(dirty).toHaveBeenLastCalledWith(true));
  expect(settings).toHaveAccessibleDescription(/消息草稿未发送/);
  const messagesNode = document.querySelector(".messages");
  const composerNode = document.querySelector(".agent-message-composer");
  settings.focus();
  fireEvent.click(settings);
  expect(
    screen.getByRole("dialog", { name: "会话与设置" }).closest(".chat-layout"),
  ).toBeNull();
  expect(document.querySelector(".messages")).toBe(messagesNode);
  expect(document.querySelector(".agent-message-composer")).toBe(composerNode);
  const debug = screen.getByRole("checkbox", { name: "固定调试修订 r2" });
  fireEvent.click(debug);
  expect(debug).not.toBeChecked();
  await waitFor(() =>
    expect(requests.some((request) => request.path.endsWith("/purge"))).toBe(
      true,
    ),
  );
  const helperReads = requests.filter(
    (request) =>
      request.path.endsWith("/purge") || request.path.includes("/versions?"),
  ).length;
  fireEvent.click(screen.getByRole("button", { name: "关闭侧栏" }));
  expect(settings).toHaveAttribute("aria-expanded", "false");
  expect(settings).toHaveFocus();
  expect(screen.getByLabelText("结构化 JSON 输入")).toBe(json);
  expect(content).toHaveValue("未发送说明");
  expect(json).toHaveValue('{"decision":"未应用"}');
  fireEvent.click(settings);
  expect(screen.getByRole("checkbox", { name: "固定调试修订 r2" })).toBe(debug);
  expect(debug).not.toBeChecked();
  expect(
    requests.filter(
      (request) =>
        request.path.endsWith("/purge") || request.path.includes("/versions?"),
    ),
  ).toHaveLength(helperReads);
  expect(requests.filter((request) => request.method === "POST")).toHaveLength(
    0,
  );
});

it("设置收起时仍展示服务端占用、人工等待与权限限制", async () => {
  mocks.permissions = ["read"];
  render(<AgentChat profileId="profile" revision={2} />);
  await selectExisting();
  const settings = screen.getByRole("button", { name: "会话与设置" });
  expect(settings).toHaveAttribute("aria-expanded", "false");
  expect(settings).toHaveAccessibleDescription(/活动运行占用中/);
  expect(screen.getByText("待人工确认")).toBeVisible();
  expect(screen.getByRole("button", { name: "发送" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "新建会话" })).toBeDisabled();
  expect(
    screen.queryByRole("button", { name: "确认执行" }),
  ).not.toBeInTheDocument();
});

it("会话目录错误在设置收起时直接可见且可以重试", async () => {
  const original = fetch;
  let failRead = true;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      if (failRead && input.includes("/agent-threads?"))
        return Response.json(
          { error: { code: "FORBIDDEN", message: "会话目录暂不可读" } },
          { status: 403 },
        );
      return original(input, options);
    }),
  );
  render(<AgentChat profileId="profile" revision={2} />);
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "会话目录暂不可读",
  );
  expect(screen.getByRole("alert")).toBeVisible();
  expect(screen.getByRole("button", { name: "会话与设置" })).toHaveAttribute(
    "aria-expanded",
    "false",
  );
  failRead = false;
  fireEvent.click(screen.getByRole("button", { name: "重试" }));
  await chooseSelect("会话", "空闲会话");
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("模型持久消息展示安全Markdown表格，用户原文继续按文本读取", async () => {
  activeId = null;
  const original = fetch;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      if (new URL(url, "http://localhost").pathname.endsWith("/messages/page"))
        return Response.json(
          agentMessagePageFixture(
            {
              items: [
                {
                  id: "assistant",
                  role: "assistant",
                  content:
                    "## 证据摘要\n\n|项目|状态|\n|---|---|\n|订单|完成|\n\n<script>alert(1)</script>\n\n![远程](https://example.com/image.png)",
                },
                { id: "user", role: "user", content: "## 用户原文" },
              ],
              total: 2,
            },
            url,
          ),
        );
      return original(url, options);
    }),
  );
  const view = render(<AgentChat profileId="profile" revision={1} />);
  await chooseSelect("会话", "空闲会话");
  expect(
    await screen.findByRole("heading", { name: "证据摘要" }),
  ).toBeInTheDocument();
  expect(screen.getByRole("table")).toHaveTextContent("订单完成");
  expect(screen.getByText("## 用户原文")).toBeInTheDocument();
  expect(view.container.querySelector("script, img")).toBeNull();
});

it("离页返回后从最近历史运行恢复失败正文和回执入口，不恢复占用或自动重发", async () => {
  activeId = null;
  latestId = "run-existing";
  runStatus = "FAILED";
  writerStopped = true;
  const failedEvents: AgentEvent[] = [
    {
      id: "run-existing:1",
      sequence: 1,
      type: "model.attempt.started",
      payload: { call_index: 1 },
    },
    {
      id: "run-existing:2",
      sequence: 2,
      type: "message.delta",
      payload: { content: "已完成的部分分析仍保留" },
    },
    {
      id: "run-existing:3",
      sequence: 3,
      type: "run.status",
      payload: { id: "run-existing", status: "FAILED" },
    },
  ];
  mocks.stream.mockImplementation((runId) => ({
    events: runId === "run-existing" ? failedEvents : [],
    error: "",
    connected: false,
  }));
  const view = render(<AgentChat profileId="profile" revision={1} />);
  await chooseSelect("会话", "等待中的会话");
  await screen.findByText("已完成的部分分析仍保留");
  view.unmount();
  const returned = render(<AgentChat profileId="profile" revision={1} />);
  await screen.findByText("失败");
  expect(screen.getByText("已完成的部分分析仍保留")).toBeVisible();
  expect(screen.getByText("回复未完成")).toBeVisible();
  expect(screen.getByText(/失败原因：数据库连接未绑定/)).toBeVisible();
  expect(screen.getByText(/最近运行 r1：/)).toHaveTextContent(
    "最近运行 r1：失败",
  );
  expect(
    screen.getByRole("button", { name: "核验数据库执行回执" }),
  ).toBeVisible();
  expect(screen.getByRole("button", { name: "发送" })).toBeEnabled();
  expect(
    screen.queryByRole("button", { name: "停止" }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole("region", { name: "等待人工确认" }),
  ).not.toBeInTheDocument();
  expect(requests.filter((request) => request.method === "POST")).toHaveLength(
    0,
  );
  expect(mocks.stream).toHaveBeenLastCalledWith("run-existing", 0);
  await chooseSelect("会话", "空闲会话");
  expect(screen.queryByText("已完成的部分分析仍保留")).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "核验数据库执行回执" }),
  ).not.toBeInTheDocument();
  await chooseSelect("会话", "等待中的会话");
  await screen.findByText("已完成的部分分析仍保留");
  mocks.permissions = [];
  returned.rerender(<AgentChat profileId="profile" revision={1} />);
  expect(screen.queryByText("已完成的部分分析仍保留")).not.toBeInTheDocument();
  expect(mocks.stream).toHaveBeenLastCalledWith("", 0);
});

it("正式旧会话仅提示已知发布指针，打开原设置保留消息且不自动采用", async () => {
  activeId = null;
  const view = render(
    <AgentChat profileId="profile" revision={99} initialMode="published" />,
  );
  await chooseSelect("会话", "空闲会话");
  await screen.findByText("下一轮使用 r1");
  expect(
    screen.queryByRole("button", { name: /已发布.*可采用/ }),
  ).not.toBeInTheDocument();
  view.rerender(
    <AgentChat
      profileId="profile"
      revision={99}
      publishedRevision={1}
      initialMode="published"
    />,
  );
  expect(
    screen.queryByRole("button", { name: /已发布.*可采用/ }),
  ).not.toBeInTheDocument();
  view.rerender(
    <AgentChat
      profileId="profile"
      revision={99}
      publishedRevision={2}
      initialMode="published"
    />,
  );
  fireEvent.change(screen.getByLabelText("消息"), {
    target: { value: "保留当前会话上下文" },
  });
  fireEvent.click(screen.getByRole("button", { name: "已发布 r2 可采用" }));
  expect(screen.getByRole("dialog", { name: "会话与设置" })).toBeVisible();
  expect(
    screen.getByRole("button", { name: "会话配置：固定 r1" }),
  ).toBeVisible();
  expect(screen.getByLabelText("消息")).toHaveValue("保留当前会话上下文");
  expect(screen.getByText("下一轮使用 r1")).toBeInTheDocument();
  expect(requests.filter(({ method }) => method === "POST")).toEqual([]);
});

it("调试会话不以发布提示替代明确固定的调试修订", async () => {
  activeId = null;
  render(
    <AgentChat
      profileId="profile"
      revision={2}
      publishedRevision={2}
      initialMode="debug"
    />,
  );
  await chooseSelect("会话", "空闲会话");
  await screen.findByText(/下一轮调试 r2/);
  expect(
    screen.queryByRole("button", { name: /已发布.*可采用/ }),
  ).not.toBeInTheDocument();
  expect(requests.filter(({ method }) => method === "POST")).toEqual([]);
});

it("运行时停止立即发取消，保留纠正草稿并等待写入者确认退出", async () => {
  runStatus = "RUNNING";
  writerStopped = false;
  render(<AgentChat profileId="profile" revision={1} />);
  await findSelectOption("会话", "等待中的会话");
  await chooseSelect(screen.getByLabelText("会话"), "等待中的会话");
  const correction = await screen.findByLabelText("纠正消息");
  fireEvent.change(correction, { target: { value: "尚未发送的纠正" } });
  fireEvent.click(screen.getByRole("button", { name: "停止" }));
  await waitFor(() =>
    expect(
      requests.filter((item) => item.path.endsWith("/cancel")),
    ).toHaveLength(1),
  );
  await screen.findByText("正在停止，等待执行器确认停写后可开始下一轮。");
  expect(screen.getByRole("button", { name: "停止中…" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "发送" })).toBeDisabled();
  expect(screen.getByLabelText("消息")).toHaveValue("尚未发送的纠正");
  writerStopped = true;
  activeId = null;
  await waitFor(
    () => expect(screen.getByRole("button", { name: "发送" })).toBeEnabled(),
    { timeout: 2500 },
  );
  expect(screen.getByLabelText("消息")).toHaveValue("尚未发送的纠正");
  expect(
    screen.queryByRole("button", { name: "停止中…" }),
  ).not.toBeInTheDocument();
});
