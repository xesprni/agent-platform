/** 验证整条消息复制原文、失败可重试和流式完成边界，不以渲染文本替代原值。 */
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ToastProvider } from "../../components/ui";
import { AgentChatMessage } from "./AgentChatMessage";
import { AgentEventTimeline } from "./AgentEventTimeline";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it.each([
  ["user", "用户", "  用户原文\n第二行 <b>保留字面量</b>\n"],
  [
    "assistant",
    "助手",
    "**分析结果**\n\n```sql\nSELECT 1;\n```\n\n- 完整原文\n",
  ],
])("复制%s消息保留完整原文并显示成功反馈", async (role, label, content) => {
  const user = userEvent.setup();
  const write = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
  render(
    <ToastProvider>
      <AgentChatMessage role={role} content={content} />
    </ToastProvider>,
  );
  await user.click(
    screen.getByRole("button", { name: `复制${label}消息原文` }),
  );
  expect(write).toHaveBeenCalledExactlyOnceWith(content);
  expect(await screen.findByText("消息原文已复制")).toBeVisible();
});

it("复制被拒绝时保留消息、显示内联错误，并允许重试", async () => {
  const user = userEvent.setup();
  const content = "**保持原文**\n\n不会因复制失败而清除。";
  const write = vi
    .spyOn(navigator.clipboard, "writeText")
    .mockRejectedValueOnce(new Error("denied"))
    .mockResolvedValue();
  render(
    <ToastProvider>
      <AgentChatMessage role="assistant" content={content} />
    </ToastProvider>,
  );
  await user.click(screen.getByRole("button", { name: "复制助手消息原文" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("复制失败");
  expect(screen.getByText("保持原文")).toBeVisible();
  expect(screen.queryByText("消息原文已复制")).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "复制助手消息原文" }));
  expect(await screen.findByText("消息原文已复制")).toBeVisible();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(write).toHaveBeenNthCalledWith(2, content);
});

it("生成中的回复禁用整条复制，完成后复制最终正文而非增量", async () => {
  const user = userEvent.setup();
  const write = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
  const view = render(
    <AgentEventTimeline
      runId="run"
      events={[
        {
          id: "1",
          sequence: 1,
          type: "message.delta",
          payload: { content: "部分" },
        },
      ]}
      persistedReplies={[]}
    />,
  );
  const pending = screen.getByRole("button", {
    name: "回复生成中，完成后可复制",
  });
  expect(pending).toBeDisabled();
  await user.click(pending);
  expect(write).not.toHaveBeenCalled();
  const finalContent = "**最终正文**\n\n包含完成时的全部内容。";
  view.rerender(
    <AgentEventTimeline
      runId="run"
      events={[
        {
          id: "1",
          sequence: 1,
          type: "message.delta",
          payload: { content: "部分" },
        },
        {
          id: "2",
          sequence: 2,
          type: "message.completed",
          payload: { content: finalContent },
        },
      ]}
      persistedReplies={[]}
    />,
  );
  await user.click(screen.getByRole("button", { name: "复制助手消息原文" }));
  await waitFor(() =>
    expect(write).toHaveBeenCalledExactlyOnceWith(finalContent),
  );
});

it("整条消息和代码块复制分别使用各自原文", async () => {
  const user = userEvent.setup();
  const write = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
  const content = '说明\n\n```json\n{"ok":true}\n```\n';
  render(<AgentChatMessage role="assistant" content={content} />);
  await user.click(screen.getByRole("button", { name: "复制内容" }));
  expect(write).toHaveBeenLastCalledWith('{"ok":true}');
  await user.click(screen.getByRole("button", { name: "复制助手消息原文" }));
  expect(write).toHaveBeenLastCalledWith(content);
});
