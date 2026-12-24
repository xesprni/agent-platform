/** 通过实际表单、三栏和协作卡验证请求字段。 */
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { DebugModeProvider } from "../../components/DebugMode";
import { ToastProvider } from "../../components/ui";
import { api, ApiError } from "../../api/client";
import BotsPage from "./BotsPage";
import { BotApi, type Bot, type Team, type Workspace } from "./api";

const bot: Bot = {
  uid: "a",
  name: "总控",
  description: "协调",
  soul_prompt: "先确认",
  enabled: true,
  needs: 1,
  restricted: false,
  partners: ["b"],
  agent_uid: "published",
  agent_revision: 2,
  revision: 3,
  external: false,
  applications: [],
  avatar: "总",
  color: "primary",
};
const team: Team = {
  bots: [bot, { ...bot, uid: "b", name: "报表", partners: [], needs: 0 }],
  applications: [],
  admin: true,
  agents: [{ uid: "published", revision: 2, name: "可用版本" }],
};
const workspace: Workspace = {
  chats: [{ uid: "home", home: true, title: "主页对话", thread_uid: null }],
  items: [
    {
      uid: "task",
      title: "制作报告",
      revision: 5,
      choices: ["发内部", "暂缓"],
      state: "needs_you",
      question: "现在发布吗？",
      context: "审批完成",
      done_means: "收到确认",
      chat_uid: "side",
      events: ["已检查"],
    },
  ],
  memories: [
    {
      uid: "m",
      topic: "习惯",
      content: "用中文",
      source: "手动记录",
      active: true,
      created_at: "2026-12-12",
      revision: 2,
    },
  ],
  remotes: [],
};

async function renderTeam(data = team, space = workspace, truncate = false) {
  vi.spyOn(BotApi, "team").mockResolvedValue(data);
  vi.spyOn(BotApi, "workspace").mockResolvedValue(space);
  vi.spyOn(BotApi, "history").mockResolvedValue({
    chat: space.chats[0],
    turns_truncated: truncate,
    messages_truncated: truncate,
    turns: [],
    messages: [
      {
        uid: "reply",
        kind: "reply",
        source: "报表",
        target: "总控",
        correlation_id: "chain",
        content: "已核对",
        pending: false,
        hop_depth: 1,
      },
    ],
  });
  render(
    <MemoryRouter>
      <ToastProvider>
        <BotsPage />
      </ToastProvider>
    </MemoryRouter>,
  );
  await screen.findByText("现在发布吗？");
  return userEvent.setup();
}
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});
it("工作台三栏、回报卡和快捷回复绑定所见任务修订", async () => {
  const change = vi.spyOn(BotApi, "change").mockResolvedValue({ uid: "task" });
  const user = await renderTeam();
  expect(screen.getByRole("navigation", { name: "我的助手" })).toBeVisible();
  expect(screen.getByText("已回报")).toBeVisible();
  expect(screen.getByText("已核对")).toBeVisible();
  expect(screen.getByText("制作报告")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "暂缓" }));
  expect(change).toHaveBeenCalledWith("a", workspace.items[0], {
    state: "in_progress",
    note: "暂缓",
  });
});
it("按模板新建助手并绑定已发布版本", async () => {
  const save = vi.spyOn(BotApi, "save").mockResolvedValue({ uid: "a" });
  const user = await renderTeam();
  await user.click(screen.getByRole("button", { name: "新建助手" }));
  await user.click(screen.getByRole("combobox", { name: "角色模板" }));
  await user.click(screen.getByRole("option", { name: "财务报表助手" }));
  await user.click(screen.getByRole("button", { name: "创建助手" }));
  expect(save).toHaveBeenCalledWith(
    expect.objectContaining({
      name: "财务报表助手",
      agent_revision: 2,
      agent_uid: "published",
    }),
  );
});
it("新增与编辑记忆时传递独立的版本", async () => {
  const save = vi.spyOn(BotApi, "memory").mockResolvedValue({ uid: "m" });
  const user = await renderTeam();
  await user.click(screen.getByRole("tab", { name: "记忆" }));
  await user.click(screen.getByRole("button", { name: "新增记忆" }));
  await user.type(screen.getByLabelText("事实内容"), "先说结论");
  await user.click(screen.getByRole("button", { name: "保存记忆" }));
  expect(save).toHaveBeenCalledWith(
    "a",
    expect.objectContaining({ content: "先说结论", revision: 0 }),
    undefined,
  );
  await user.click(screen.getByRole("button", { name: "编辑" }));
  await user.type(screen.getByLabelText("事实内容"), "答复");
  await user.click(screen.getByRole("button", { name: "保存记忆" }));
  expect(save).toHaveBeenCalledWith(
    "a",
    expect.objectContaining({ content: "用中文答复", revision: 2 }),
    "m",
  );
});
it("确认遗忘才发出删除请求", async () => {
  const forget = vi.spyOn(BotApi, "forget").mockResolvedValue(null);
  const user = await renderTeam();
  await user.click(screen.getByRole("tab", { name: "记忆" }));
  await user.click(screen.getByRole("button", { name: "遗忘" }));
  expect(forget).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "确认遗忘" }));
  expect(forget).toHaveBeenCalledWith("a", workspace.memories[0]);
});
it("直接提及伙伴并查看安全卡片", async () => {
  const send = vi.spyOn(BotApi, "send").mockResolvedValue({ uid: "message" });
  vi.spyOn(BotApi, "card").mockResolvedValue({
    name: "总控",
    description: "协调",
    url: "https://example.test/a2a",
    version: "3",
    authentication: { schemes: ["Bearer"] },
    capabilities: { streaming: false },
    skills: [],
    defaultInputModes: ["text"],
    defaultOutputModes: ["text"],
  });
  const user = await renderTeam();
  await user.type(screen.getByLabelText("消息"), "@报表 核对");
  await user.click(screen.getByRole("button", { name: "发起协作" }));
  expect(send).toHaveBeenCalledWith(
    "a",
    "home",
    expect.objectContaining({ content: "核对" }),
    { target: "b", kind: "handoff" },
  );
  await user.click(screen.getByRole("tab", { name: "设置与 A2A" }));
  await waitFor(() => expect(screen.getByText("Agent Card")).toBeVisible());
  expect(await screen.findByText(/example.test/)).toBeVisible();
});

it("切换助手保留导航焦点，跨页打开对话保留任务草稿", async () => {
  const user = await renderTeam();
  const nav = screen.getByRole("button", { name: /报表\s*已启用/ });
  await user.click(nav);
  await waitFor(() => expect(nav).toHaveAttribute("aria-pressed", "true"));
  expect(nav).toHaveFocus();
  const draft = screen.getByLabelText("回复确认问题");
  await user.type(draft, "未提交意见");
  vi.mocked(BotApi.history).mockResolvedValue({
    chat: { uid: "side", title: "早期对话", home: false, thread_uid: null },
    messages: [],
    turns: [],
  });
  const open = screen.getByRole("button", { name: "打开对话" });
  await user.click(open);
  expect(open).toHaveFocus();
  expect(await screen.findByText("任务 · 早期对话")).toBeVisible();
  expect(draft).toHaveValue("未提交意见");
  expect(BotApi.history).toHaveBeenLastCalledWith(
    "b",
    "side",
    expect.any(AbortSignal),
  );
});

it("展示 100 和 40 条截断提示，长选项可访问，逐字输出不进入播报区", async () => {
  const long = "Y".repeat(120);
  await renderTeam(
    { ...team, bots_truncated: true },
    {
      ...workspace,
      chats_truncated: true,
      items_truncated: true,
      items: [{ ...workspace.items[0], choices: [long] }],
    },
    true,
  );
  expect(screen.getAllByText(/100/)).toHaveLength(3);
  expect(screen.getAllByText(/40/)).toHaveLength(2);
  expect(screen.getByRole("button", { name: long })).toBeVisible();
  expect(document.querySelector(".bot-feed")).not.toHaveAttribute("aria-live");
  expect(document.querySelector(".bot-chat [role=status]")).toHaveAttribute(
    "aria-live",
    "polite",
  );
  expect(screen.getByRole("tabpanel", { name: "任务项" })).toBeVisible();
  expect(screen.getByRole("complementary", { name: "助手详情" })).toBeVisible();
});

it("允许清理已归档的伙伴，关闭开放接口时同步移除应用", async () => {
  const save = vi.spyOn(BotApi, "save").mockResolvedValue({ uid: "a" });
  vi.spyOn(BotApi, "card").mockRejectedValue(new Error("不可见"));
  const user = await renderTeam({
    ...team,
    bots: [{ ...bot, external: true, applications: ["disabled"] }],
  });
  await user.click(screen.getByRole("tab", { name: "设置与 A2A" }));
  await user.click(screen.getByRole("switch", { name: "对外开放 A2A" }));
  await user.click(screen.getByRole("button", { name: "移除未列出的授权" }));
  await user.click(screen.getByRole("button", { name: "保存设置" }));
  expect(save).toHaveBeenCalledWith(
    expect.objectContaining({
      partners: [],
      external: false,
      applications: [],
    }),
    "a",
  );
});

it("后台标签页不发请求，恢复可见后重读并清除读取错误", async () => {
  const user = await renderTeam();
  const directory = vi.mocked(BotApi.team);
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
  document.dispatchEvent(new Event("visibilitychange"));
  await user.click(screen.getByRole("button", { name: "刷新团队" }));
  expect(directory).toHaveBeenCalledTimes(1);
  directory.mockRejectedValueOnce(new Error("短暂不可用"));
  hidden.mockReturnValue(false);
  document.dispatchEvent(new Event("visibilitychange"));
  expect(await screen.findByText(/短暂不可用/)).toBeVisible();
  document.dispatchEvent(new Event("visibilitychange"));
  await waitFor(() =>
    expect(screen.queryByText(/短暂不可用/)).not.toBeInTheDocument(),
  );
  expect(directory).toHaveBeenCalledTimes(3);
});

it("跨任务和记忆标签保存同一助手的设置草稿", async () => {
  vi.spyOn(BotApi, "card").mockRejectedValue(new Error("预览不可用"));
  const user = await renderTeam();
  const settings = screen.getByRole("tab", { name: "设置与 A2A" });
  expect(BotApi.card).not.toHaveBeenCalled();
  await user.click(settings);
  await user.type(screen.getByDisplayValue("总控"), "草稿");
  await user.click(screen.getByRole("tab", { name: "记忆" }));
  await user.click(screen.getByRole("tab", { name: "任务项" }));
  await user.click(settings);
  expect(screen.getByDisplayValue("总控草稿")).toBeVisible();
  await user.click(screen.getByRole("button", { name: /报表\s*已启用/ }));
  await screen.findByRole("button", { name: /报表\s*已启用/, pressed: true });
  await user.click(settings);
  expect(screen.getByDisplayValue("报表")).toBeVisible();
  expect(screen.queryByDisplayValue("总控草稿")).toBeNull();
});

it.each([401, 403, 404])(
  "读取遇到 %i 后不再自动重试，手工刷新可恢复",
  async (status) => {
    const user = await renderTeam();
    const directory = vi.mocked(BotApi.team);
    directory.mockRejectedValueOnce(
      new ApiError(status, "BOT_NOT_AVAILABLE", "无法读取助手"),
    );
    await user.click(screen.getByRole("button", { name: "刷新团队" }));
    expect(await screen.findByText(/无法读取助手/)).toBeVisible();
    expect(screen.queryByText(/BOT_NOT_AVAILABLE/)).toBeNull();
    vi.useFakeTimers();
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
      await vi.advanceTimersByTimeAsync(120000);
    });
    expect(directory).toHaveBeenCalledTimes(2);
    vi.useRealTimers();
    await user.click(screen.getByRole("button", { name: "刷新团队" }));
    await waitFor(() =>
      expect(screen.queryByText(/无法读取助手/)).toBeNull(),
    );
    expect(directory).toHaveBeenCalledTimes(3);
  },
);

it("读取失败按有上限的指数退避，成功后清空错误并恢复空闲节拍", async () => {
  await renderTeam();
  vi.useFakeTimers();
  const directory = vi.mocked(BotApi.team);
  const delays = [3000, 6000, 12000, 24000, 48000, 60000, 60000];
  for (let failure = 0; failure < delays.length; failure++)
    directory.mockRejectedValueOnce(
      new ApiError(503, "TASK_UNAVAILABLE", "稍后重试"),
    );
  await act(async () => {
    document.dispatchEvent(new Event("visibilitychange"));
  });
  expect(screen.getByText(/稍后重试/)).toBeVisible();
  expect(screen.queryByText(/TASK_UNAVAILABLE/)).toBeNull();
  for (const [index, delay] of delays.entries()) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(delay - 1);
    });
    expect(directory).toHaveBeenCalledTimes(index + 2);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(directory).toHaveBeenCalledTimes(index + 3);
  }
  expect(screen.queryByText(/稍后重试/)).toBeNull();
  await act(async () => {
    await vi.advanceTimersByTimeAsync(15000);
  });
  expect(directory).toHaveBeenCalledTimes(delays.length + 3);
});

it("同名 @ 伙伴必须指定编号才能派发", async () => {
  const send = vi.spyOn(BotApi, "send").mockResolvedValue({ uid: "delivered" });
  const user = await renderTeam({
    ...team,
    bots: [
      { ...bot, partners: ["b", "c"] },
      team.bots[1],
      { ...team.bots[1], uid: "c" },
    ],
  });
  await user.type(screen.getByLabelText("消息"), "@报表 核对");
  expect(screen.getByText(/有多位伙伴匹配/)).toBeVisible();
  expect(screen.getByRole("button", { name: "发送" })).toBeDisabled();
  await user.keyboard("{Control>}{Enter}{/Control}");
  expect(send).not.toHaveBeenCalled();
  await user.click(screen.getByRole("combobox", { name: "协作伙伴" }));
  await user.click(screen.getByRole("option", { name: "@报表 · c" }));
  await user.click(screen.getByRole("button", { name: "发起协作" }));
  expect(send).toHaveBeenCalledWith(
    "a",
    "home",
    expect.objectContaining({ content: "核对" }),
    { target: "c", kind: "handoff" },
  );
});

it("按序追加 SSE 正文，去重并在终态用持久回复替换临时内容", async () => {
  const user = await renderTeam();
  let push: (seq: number, text: string) => void = () => {
    throw new Error("尚未订阅");
  };
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      push = (sequence, content) =>
        controller.enqueue(
          new TextEncoder().encode(
            "data: " +
              JSON.stringify({
                id: "run:" + sequence,
                sequence,
                type: "message.delta",
                payload: { content },
              }) +
              "\n\n",
          ),
        );
    },
  });
  const transport = vi
    .spyOn(api, "authenticatedFetch")
    .mockResolvedValue(new Response(stream));
  const turn = {
    uid: "run",
    status: "RUNNING",
    attempt: 1,
    thread_uid: "session",
    agent_uid: "engine",
    content: "进度",
    output: "",
    created_at: "2026-12-24T00:00:00Z",
  };
  const history = { chat: workspace.chats[0], messages: [], turns: [turn] };
  vi.mocked(BotApi.history).mockResolvedValue(history);
  await user.click(screen.getByRole("button", { name: "刷新团队" }));
  await waitFor(() => expect(transport).toHaveBeenCalledOnce());
  await act(async () => {
    push(1, "第一段");
  });
  expect(await screen.findByText("第一段")).toBeVisible();
  await act(async () => {
    push(1, "重复");
    push(2, "第二段");
  });
  expect(await screen.findByText("第一段第二段")).toBeVisible();
  expect(document.querySelector(".bot-chat [role=status]")).toHaveTextContent(
    "处理中",
  );
  vi.mocked(BotApi.history).mockResolvedValue({
    ...history,
    turns: [{ ...turn, status: "SUCCEEDED", output: "最终报告" }],
  });
  await user.click(screen.getByRole("button", { name: "刷新团队" }));
  expect(await screen.findByText("最终报告")).toBeVisible();
  expect(screen.queryByText("第一段第二段")).toBeNull();
});

it.each([false, true])("助手团队仅在调试模式显示技术详情 %s", async (enabled) => {
  vi.spyOn(BotApi, "team").mockRejectedValue(
    new ApiError(403, "BOT_NOT_AVAILABLE", "无法读取助手", "trace-bot-qa"),
  );
  render(
    <MemoryRouter>
      <DebugModeProvider initial={enabled}>
        <ToastProvider>
          <BotsPage />
        </ToastProvider>
      </DebugModeProvider>
    </MemoryRouter>,
  );
  expect(await screen.findByText(/无法读取助手/)).toBeVisible();
  expect(document.body.textContent?.includes("BOT_NOT_AVAILABLE")).toBe(enabled);
  expect(document.body.textContent?.includes("trace-bot-qa")).toBe(enabled);
});
