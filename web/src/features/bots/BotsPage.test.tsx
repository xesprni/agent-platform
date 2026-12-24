/** 通过实际表单、三栏和协作卡验证请求字段。 */
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { ToastProvider } from "../../components/ui";
import BotsPage from "./BotsPage";
import { BotApi, type Bot, type Team, type Workspace } from "./api";

const bot: Bot = {
  uid: "a",
  name: "总控",
  description: "协调",
  soul_prompt: "先确认",
  enabled: true,
  needs: 1,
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

async function renderTeam() {
  vi.spyOn(BotApi, "team").mockResolvedValue(team);
  vi.spyOn(BotApi, "workspace").mockResolvedValue(workspace);
  vi.spyOn(BotApi, "history").mockResolvedValue({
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
