/** 从实际对话入口发起下一轮，检查上一轮留在原位置，重新打开也能读取。 */
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { agentMessagePageFixture } from "../../test-support/agentMessagePage";
import { chooseSelect } from "../../test-support/select";
import { AgentChat } from "./AgentChat";
import type { AgentEvent, AgentMessage } from "./types";

vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "operator", tenant_id: "tenant" },
    can: () => true,
  }),
}));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

function turnEvent(
  run: string,
  sequence: number,
  type: string,
  payload: AgentEvent["payload"],
): AgentEvent {
  return {
    id: `${run}:${sequence}`,
    sequence,
    type,
    payload,
    created_at: "2026-11-19T02:00:00Z",
  };
}

/** 第一轮终态已落库；发送消息产生第二轮，页面重挂载后依然读取同一个服务端会话。 */
function mockConversation(status: string, finalReply: string | null) {
  const oldId = "run-before";
  const newId = "run-after";
  const previousText = finalReply || "上轮产生的过程正文";
  const messages: AgentMessage[] = [
    { id: "first", run_id: oldId, role: "user", content: "第一轮问题" },
  ];
  // 旧库可能留有空的助手行，不能覆盖已写入事件的过程正文。
  if (finalReply !== null)
    messages.push({
      id: "reply",
      run_id: oldId,
      role: "assistant",
      content: finalReply,
    });
  const oldEvents = [
    turnEvent(oldId, 1, "tool.started", {
      name: "名单读取",
      tool_call_id: "lookup",
    }),
    turnEvent(oldId, 2, "tool.completed", {
      name: "名单读取",
      tool_call_id: "lookup",
    }),
    turnEvent(oldId, 3, "model.attempt.started", { call_index: 2 }),
    turnEvent(oldId, 4, "message.delta", { content: previousText }),
    ...(finalReply === null
      ? [turnEvent(oldId, 5, "message.delta", { content: "后续过程片段" })]
      : [turnEvent(oldId, 5, "message.completed", { content: finalReply })]),
    turnEvent(oldId, 6, "run.status", { id: oldId, status }),
  ];
  const liveEvents = [
    turnEvent(newId, 1, "message.delta", { content: "新一轮实时正文" }),
  ];
  let activeRun: string | null = null;
  const posts: string[] = [];
  const streams: string[] = [];
  const recordCursors: number[] = [];
  const replyCursors: number[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const path = url.pathname.replace("/admin/riskcenter", "");
      if (options?.method === "POST") posts.push(path);
      if (path === "/agents/profile")
        return Response.json({ active_revision: 1 });
      if (path.endsWith("/versions/1"))
        return Response.json({
          revision: 1,
          published: true,
          config: {
            prompt: { input_mode: "text" },
            memory: { enabled: true },
          },
        });
      if (path.endsWith("/versions") || path.endsWith("/steering"))
        return Response.json({ items: [], total: 0 });
      if (path === "/agent-threads")
        return Response.json({
          items: [
            {
              id: "thread",
              profile_id: "profile",
              profile_revision: 1,
              input_mode: "text",
              title: "多轮会话",
              active_run_id: activeRun,
              latest_run_id: activeRun ?? oldId,
            },
          ],
          total: 1,
        });
      if (
        path === "/agent-threads/thread/messages" &&
        options?.method === "POST"
      ) {
        activeRun = newId;
        const { content } = JSON.parse(String(options.body));
        messages.push({ id: "second", run_id: newId, role: "user", content });
        return Response.json({
          id: newId,
          status: "QUEUED",
          profile_revision: 1,
        });
      }
      if (path.endsWith("/messages/page")) {
        const page = agentMessagePageFixture(
          { items: messages, total: messages.length },
          url,
        );
        return Response.json({
          ...page,
          reply_previews:
            !finalReply && page.items.some((item) => item.run_id === oldId)
              ? {
                  [oldId]: {
                    content: previousText,
                    truncated: finalReply === null,
                  },
                }
              : {},
        });
      }
      if (path === `/agent-runs/${oldId}/events/page`) {
        const cursor = Number(url.searchParams.get("after"));
        const reply = url.searchParams.get("kind") === "reply";
        (reply ? replyCursors : recordCursors).push(cursor);
        const events = oldEvents.filter(
          (event) =>
            event.type !== "run.status" &&
            (event.type === "message.delta") === reply &&
            event.sequence > cursor,
        );
        const pageSize = reply ? 1 : 2;
        return Response.json({
          run_id: oldId,
          status,
          items: events.slice(0, pageSize),
          has_more: events.length > pageSize,
          next_after:
            events.length > pageSize ? events[pageSize - 1].sequence : null,
        });
      }
      if (path.endsWith("/events")) {
        streams.push(path);
        const events =
          path === `/agent-runs/${oldId}/events` ? oldEvents : liveEvents;
        return new Response(
          events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join(""),
          {
            headers: { "Content-Type": "text/event-stream" },
          },
        );
      }
      if (path === `/agent-runs/${oldId}` || path === `/agent-runs/${newId}`) {
        const old = path.endsWith(oldId);
        return Response.json({
          id: old ? oldId : newId,
          status: old ? status : "RUNNING",
          profile_revision: 1,
          writer_stopped: old,
        });
      }
      throw new Error(`未声明的多轮请求 ${path}`);
    }),
  );
  return { previousText, oldId, streams, posts, recordCursors, replyCursors };
}

it.each([
  { outcome: "失败且没有最终消息", status: "FAILED", finalReply: null },
  { outcome: "成功但最终消息为空", status: "SUCCEEDED", finalReply: "" },
  {
    outcome: "已保存最终回复",
    status: "SUCCEEDED",
    finalReply: "上轮已完成正文",
  },
])(
  "上一轮$outcome，发送新消息后之前的正文与调用仍可读",
  async ({ status, finalReply }) => {
    const { previousText, oldId, streams, posts, recordCursors, replyCursors } =
      mockConversation(status, finalReply);
    const first = render(<AgentChat profileId="profile" revision={1} />);
    await chooseSelect("会话", "多轮会话");
    expect(await screen.findByText(new RegExp(previousText))).toBeVisible();
    expect(await screen.findByText("工具 名单读取")).toBeVisible();
    fireEvent.change(screen.getByLabelText("消息"), {
      target: { value: "继续分析" },
    });
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "发送" })).toBeEnabled(),
    );
    fireEvent.click(screen.getByRole("button", { name: "发送" }));
    expect(await screen.findByText("新一轮实时正文")).toBeVisible();
    expect(screen.getByText(previousText)).toBeVisible();
    first.unmount();
    streams.length = 0;
    render(<AgentChat profileId="profile" revision={1} />);
    expect(await screen.findByText("新一轮实时正文")).toBeVisible();
    const oldReply = await screen.findByText(previousText);
    expect(oldReply).toBeVisible();
    expect(screen.getAllByText(previousText)).toHaveLength(1);
    expect(screen.getAllByRole("article")).toHaveLength(4);
    if (!finalReply)
      expect(oldReply.closest("article")).toHaveTextContent("过程输出");
    expect(
      oldReply.compareDocumentPosition(screen.getByText("继续分析")) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(recordCursors).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "查看本轮执行记录" }));
    const records = await screen.findByRole("region", {
      name: "查看本轮执行记录",
    });
    expect(await within(records).findByText("工具 名单读取")).toBeVisible();
    expect(
      within(records).queryByRole("button", { name: /停止|确认执行|拒绝执行/ }),
    ).not.toBeInTheDocument();
    expect(recordCursors).toEqual([0]);
    fireEvent.click(within(records).getByRole("button", { name: "下一页" }));
    expect(await within(records).findByText("第2次模型请求")).toBeVisible();
    expect(recordCursors).toEqual([0, 2]);
    expect(replyCursors).toEqual([]);
    if (finalReply === null) {
      fireEvent.click(screen.getByRole("button", { name: "分段阅读过程输出" }));
      const reader = screen.getByRole("region", { name: "分段阅读过程输出" });
      expect(await within(reader).findByText(previousText)).toBeVisible();
      fireEvent.click(within(reader).getByRole("button", { name: "下一页" }));
      expect(await within(reader).findByText("后续过程片段")).toBeVisible();
      expect(replyCursors).toEqual([0, 4]);
    }
    expect(screen.getAllByRole("button", { name: "停止" })).toHaveLength(1);
    expect(streams).not.toContain(`/agent-runs/${oldId}/events`);
    expect(posts).toEqual(["/agent-threads/thread/messages"]);
  },
);
