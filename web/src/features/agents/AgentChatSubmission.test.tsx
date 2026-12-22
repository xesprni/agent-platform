import { agentMessagePageFixture } from "../../test-support/agentMessagePage";
/** 对话首条自动创建、连续调试与未知回执恢复，使用真实组件与受控HTTP替身。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { chooseSelect, readSelectedValue } from "../../test-support/select";
import { AgentChat } from "./AgentChat";
import type { AgentPolicyContext } from "./types";

vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "person", tenant_id: "tenant" },
    can: () => true,
  }),
}));
vi.mock("./useAgentEvents", () => ({
  useAgentEvents: () => ({ events: [], error: "", connected: false }),
}));
interface TestThread {
  id: string;
  profile_id: string;
  title: string;
  profile_revision: number;
  input_mode: "text" | "json";
  active_run_id: string | null;
  policy_context?: AgentPolicyContext;
}
interface RecordedRequest {
  path: string;
  body: Record<string, unknown>;
}
let threads: TestThread[];
let writes: RecordedRequest[];
let modes: Record<number, "text" | "json">;
let createFailures: number;
let sendFailures: number;
let rejectSend: boolean;
let delayedCreate: Promise<void> | null;
let publishedRevision: number;
let versionPublished: boolean;
let memoryEnabled: boolean;

beforeEach(() => {
  sessionStorage.clear();
  threads = [];
  writes = [];
  modes = { 1: "text", 2: "text" };
  createFailures = 0;
  sendFailures = 0;
  rejectSend = false;
  delayedCreate = null;
  publishedRevision = 1;
  versionPublished = true;
  memoryEnabled = true;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const path = url.pathname.replace("/admin/riskcenter", "");
      const body: Record<string, unknown> = options?.body
        ? JSON.parse(String(options.body))
        : {};
      if (options?.method === "POST") writes.push({ path, body });
      if (/^\/agents\/[^/]+$/.test(path))
        return Response.json({ active_revision: publishedRevision });
      if (/\/versions\/\d+$/.test(path)) {
        const revision = Number(path.split("/").at(-1));
        return Response.json({
          revision,
          published: versionPublished,
          config: {
            prompt: { input_mode: modes[revision] },
            memory: { enabled: memoryEnabled },
          },
        });
      }
      if (path.endsWith("/versions"))
        return Response.json({ items: [], total: 0 });
      if (path === "/agent-threads" && options?.method === "POST") {
        if (delayedCreate) await delayedCreate;
        const thread: TestThread = threads[0] ?? {
          id: "created",
          profile_id: String(body.profile_id),
          title: "自动会话",
          profile_revision:
            typeof body.debug_revision === "number"
              ? body.debug_revision
              : publishedRevision,
          input_mode:
            modes[
              typeof body.debug_revision === "number"
                ? body.debug_revision
                : publishedRevision
            ],
          active_run_id: null,
        };
        threads = [thread];
        if (createFailures-- > 0) throw new TypeError("创建回执丢失");
        return Response.json(thread);
      }
      if (path === "/agent-threads") {
        const selected = threads.filter(
          (thread) =>
            thread.profile_id === url.searchParams.get("profile_id") &&
            (!url.searchParams.has("thread_id") ||
              thread.id === url.searchParams.get("thread_id")),
        );
        return Response.json({ items: selected, total: selected.length });
      }
      if (path.endsWith("/messages") && options?.method === "POST") {
        if (rejectSend)
          return Response.json(
            { error: { code: "AGENT_INPUT_INVALID", message: "请修改输入" } },
            { status: 400 },
          );
        if (sendFailures-- > 0) throw new TypeError("消息回执丢失");
        const thread = threads.find((item) => path.includes(item.id));
        if (thread && typeof body.debug_revision === "number") {
          thread.profile_revision = body.debug_revision;
          thread.input_mode = modes[body.debug_revision];
        }
        return Response.json({
          id: "accepted",
          status: "QUEUED",
          profile_revision: thread?.profile_revision,
        });
      }
      if (new URL(path, "http://localhost").pathname.endsWith("/messages/page"))
        return Response.json(
          agentMessagePageFixture({ items: [], total: 0 }, path),
        );
      if (path.endsWith("/purge"))
        return Response.json({
          thread_id: "created",
          state: "ACTIVE",
          phase: null,
          requested_at: null,
          completed_at: null,
          error_code: null,
          retains_business_evidence: true,
        });
      throw new Error(`未声明测试请求 ${path}`);
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
const creates = () =>
  writes.filter((request) => request.path === "/agent-threads");
const messages = () =>
  writes.filter((request) => request.path.endsWith("/messages"));
async function typeAndSend(content = "开始分析") {
  fireEvent.change(screen.getByLabelText("消息"), {
    target: { value: content },
  });
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "发送" })).toBeEnabled(),
  );
  fireEvent.click(screen.getByRole("button", { name: "发送" }));
}

it("空选择可直接输入；首次发送创建一次，创建过渡保留同一编写器", async () => {
  let finishCreate = () => {};
  delayedCreate = new Promise<void>((resolve) => {
    finishCreate = resolve;
  });
  render(<AgentChat profileId="profile" revision={1} initialMode="debug" />);
  const composer = screen.getByLabelText("消息");
  expect(composer).toBeEnabled();
  expect(creates()).toHaveLength(0);
  await typeAndSend();
  expect(composer).toHaveValue("开始分析");
  await act(async () => {
    finishCreate();
  });
  await waitFor(() => expect(messages()).toHaveLength(1));
  expect(screen.getByLabelText("消息")).toBe(composer);
  expect(composer).toHaveValue("");
  expect(creates()).toHaveLength(1);
  expect(readSelectedValue(screen.getByLabelText("会话"))).toBe("created");
  expect(messages()[0].body).toMatchObject({
    content: "开始分析",
    debug_revision: 1,
    expected_profile_revision: 1,
  });
});

it("创建回执未知冻结草稿；重试复用同一创建请求且只发送一次消息", async () => {
  createFailures = 1;
  render(<AgentChat profileId="profile" revision={1} initialMode="debug" />);
  await typeAndSend("不能丢失的消息");
  const retry = await screen.findByRole("button", { name: "核验并重试" });
  expect(screen.getByLabelText("消息")).toHaveValue("不能丢失的消息");
  expect(screen.getByLabelText("消息")).toBeDisabled();
  expect(screen.getByRole("button", { name: "新建会话" })).toBeDisabled();
  fireEvent.click(retry);
  await waitFor(() => expect(messages()).toHaveLength(1));
  expect(creates()).toHaveLength(2);
  expect(creates()[1].body).toEqual(creates()[0].body);
  expect(screen.getByLabelText("消息")).toHaveValue("");
});

it("消息回执未知后保存新版仍以原修订和原消息键重试；不再创建", async () => {
  sendFailures = 1;
  const view = render(
    <AgentChat profileId="profile" revision={1} initialMode="debug" />,
  );
  await typeAndSend("第一轮");
  await screen.findByRole("button", { name: "核验并重试" });
  view.rerender(
    <AgentChat profileId="profile" revision={2} initialMode="debug" />,
  );
  fireEvent.click(screen.getByRole("button", { name: "核验并重试" }));
  await waitFor(() => expect(messages()).toHaveLength(2));
  expect(messages()[1].body).toEqual(messages()[0].body);
  expect(creates()).toHaveLength(1);
  await waitFor(() => expect(screen.getByLabelText("消息")).toHaveValue(""));
});

it("已选旧修订会话直接按新调试目标发送，保留草稿和会话身份", async () => {
  threads = [
    {
      id: "existing",
      profile_id: "profile",
      title: "上次对话",
      profile_revision: 1,
      input_mode: "text",
      active_run_id: null,
    },
  ];
  const view = render(
    <AgentChat profileId="profile" revision={1} initialMode="debug" />,
  );
  await chooseSelect("会话", "上次对话");
  const composer = screen.getByLabelText("消息");
  fireEvent.change(composer, { target: { value: "继续之前的问题" } });
  view.rerender(
    <AgentChat profileId="profile" revision={2} initialMode="debug" />,
  );
  await screen.findByText("下一轮调试 r2 · 保留当前上下文");
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "发送" })).toBeEnabled(),
  );
  expect(screen.getByLabelText("消息")).toBe(composer);
  fireEvent.click(screen.getByRole("button", { name: "发送" }));
  await waitFor(() => expect(messages()).toHaveLength(1));
  expect(creates()).toHaveLength(0);
  expect(messages()[0]).toMatchObject({
    path: "/agent-threads/existing/messages",
    body: {
      debug_revision: 2,
      expected_profile_revision: 1,
      content: "继续之前的问题",
    },
  });
});

it("新调试目标为JSON时使用目标模式；明确拒绝保留字段并允许修改", async () => {
  modes[2] = "json";
  rejectSend = true;
  threads = [
    {
      id: "existing",
      profile_id: "profile",
      title: "旧文本对话",
      profile_revision: 1,
      input_mode: "text",
      active_run_id: null,
    },
  ];
  render(<AgentChat profileId="profile" revision={2} initialMode="debug" />);
  await chooseSelect("会话", "旧文本对话");
  const json = await screen.findByLabelText("结构化 JSON 输入");
  fireEvent.change(json, { target: { value: '{"score":12}' } });
  fireEvent.click(screen.getByRole("button", { name: "发送" }));
  await screen.findByText(/请修改输入/);
  expect(messages()[0].body).toMatchObject({
    structured_input: { score: 12 },
    debug_revision: 2,
    expected_profile_revision: 1,
  });
  expect(json).toHaveValue('{"score":12}');
  expect(json).toBeEnabled();
});

it("创建等待期间切换Agent后不发送旧消息，也不把旧会话选入新Agent", async () => {
  let finishCreate = () => {};
  delayedCreate = new Promise<void>((resolve) => {
    finishCreate = resolve;
  });
  const view = render(
    <AgentChat profileId="profile" revision={1} initialMode="debug" />,
  );
  await typeAndSend("旧Agent消息");
  view.rerender(
    <AgentChat profileId="another" revision={1} initialMode="debug" />,
  );
  await act(async () => {
    finishCreate();
  });
  expect(messages()).toHaveLength(0);
  expect(readSelectedValue(screen.getByLabelText("会话"))).toBe("");
  expect(screen.getByLabelText("消息")).toHaveValue("");
});

it("新正式会话预览后发布输入模式变化，创建回执阻止旧输入误发", async () => {
  render(
    <AgentChat profileId="profile" revision={1} initialMode="published" />,
  );
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "发送" })).toBeEnabled(),
  );
  publishedRevision = 2;
  modes[2] = "json";
  await typeAndSend("原来是文本");
  await screen.findByText(/会话输入模式已变化/);
  expect(messages()).toHaveLength(0);
  expect(await screen.findByLabelText("附加说明（可选）")).toHaveValue(
    "原来是文本",
  );
  expect(screen.getByLabelText("结构化 JSON 输入")).toHaveValue("{}");
  expect(screen.getByRole("button", { name: "新建会话" })).toBeEnabled();
});

it("未知响应重试得到幂等查重后的输入拒绝时解锁，保留原文供修正", async () => {
  sendFailures = 1;
  render(<AgentChat profileId="profile" revision={1} initialMode="debug" />);
  await typeAndSend("需要修正的输入");
  const retry = await screen.findByRole("button", { name: "核验并重试" });
  rejectSend = true;
  fireEvent.click(retry);
  await screen.findByText(/请修改输入/);
  expect(screen.getByLabelText("消息")).toBeEnabled();
  expect(screen.getByLabelText("消息")).toHaveValue("需要修正的输入");
  expect(messages()[1].body).toEqual(messages()[0].body);
  expect(
    screen.queryByRole("button", { name: "核验并重试" }),
  ).not.toBeInTheDocument();
});

it("恢复关闭记忆的会话时展示真实设置，不宣传跨轮上下文延续", async () => {
  memoryEnabled = false;
  threads = [
    {
      id: "existing",
      profile_id: "profile",
      title: "无记忆会话",
      profile_revision: 1,
      input_mode: "text",
      active_run_id: null,
    },
  ];
  render(<AgentChat profileId="profile" revision={1} initialMode="debug" />);
  await chooseSelect("会话", "无记忆会话");
  await screen.findByText("下一轮调试 r1 · 配置已关闭跨轮对话记忆");
  expect(screen.queryByText(/保留当前上下文/)).not.toBeInTheDocument();
});

it("关闭调试不能把未发布修订当作正式可执行配置，草稿仍可修改", async () => {
  versionPublished = false;
  threads = [
    {
      id: "existing",
      profile_id: "profile",
      title: "未发布会话",
      profile_revision: 1,
      input_mode: "text",
      active_run_id: null,
    },
  ];
  render(<AgentChat profileId="profile" revision={1} initialMode="debug" />);
  await chooseSelect("会话", "未发布会话");
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "发送" })).toBeEnabled(),
  );
  fireEvent.change(screen.getByLabelText("消息"), {
    target: { value: "保留草稿" },
  });
  fireEvent.click(screen.getByRole("button", { name: "会话与设置" }));
  fireEvent.click(screen.getByRole("checkbox", { name: "固定调试修订 r1" }));
  fireEvent.click(screen.getByRole("button", { name: "关闭侧栏" }));
  await screen.findByText(/该会话使用未发布调试配置/);
  expect(screen.getByRole("button", { name: "发送" })).toBeDisabled();
  expect(screen.getByLabelText("消息")).toBeEnabled();
  expect(screen.getByLabelText("消息")).toHaveValue("保留草稿");
  expect(writes).toHaveLength(0);
});
