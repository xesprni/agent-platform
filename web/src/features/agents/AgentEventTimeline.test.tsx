/** 消息增量连续呈现，已持久回复不重复，未知事件仍保留原始证据。 */
import { afterEach, expect, it } from "vitest";
import { cleanup,
  fireEvent,
  screen,
  within } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import userEvent from "@testing-library/user-event";
import { AgentEventTimeline } from "./AgentEventTimeline";
import type { AgentEvent } from "./types";
afterEach(cleanup);
const event = (
  sequence: number,
  type: string,
  content: string,
): AgentEvent => ({
  id: String(sequence),
  sequence,
  type,
  payload: { content },
});
it("响应进度位于长流式正文之前，正文增长不把调用链排到末尾", () => {
  const { container } = render(
    <AgentEventTimeline
      runId="run"
      events={[
        {
          id: "start",
          sequence: 1,
          type: "model.attempt.started",
          payload: { call_index: 1 },
        },
        event(2, "message.delta", "连续正文".repeat(100)),
      ]}
      persistedReplies={[]}
    />,
  );
  expect(container.firstElementChild).toBe(
    screen.getByRole("region", { name: "响应调用链" }),
  );
  expect(container.lastElementChild).toHaveClass("message--streaming");
  expect(screen.getByRole("status")).toHaveTextContent("正在接收回复");
});
it("多段delta只渲染一份连续正文，完成且持久化后不重复展示", () => {
  const events = [
    event(1, "message.delta", "检查"),
    event(2, "message.delta", "完成"),
  ];
  const view = render(
    <AgentEventTimeline runId="run" events={events} persistedReplies={[]} />,
  );
  expect(screen.getByText("检查完成")).toBeVisible();
  expect(document.querySelectorAll(".message")).toHaveLength(1);
  view.rerender(
    <AgentEventTimeline
      runId="run"
      events={[...events, event(3, "message.completed", "检查完成")]}
      persistedReplies={[{ run_id: "run", content: "检查完成" }]}
    />,
  );
  expect(document.querySelectorAll(".message")).toHaveLength(0);
  expect(screen.getByRole("button", { name: "完整调用链（1）" })).toBeVisible();
});
it("切换run的输入数据后不保留旧正文；未知事件按需读取原文", async () => {
  const user = userEvent.setup();
  const view = render(
    <AgentEventTimeline
      runId="old-run"
      events={[event(1, "message.delta", "旧回复")]}
      persistedReplies={[]}
    />,
  );
  view.rerender(
    <AgentEventTimeline
      runId="new-run"
      events={[event(2, "future.event", "未知协议原文")]}
      persistedReplies={[]}
    />,
  );
  expect(screen.queryByText("旧回复")).not.toBeInTheDocument();
  expect(screen.queryByText(/未知协议原文/)).not.toBeInTheDocument();
  expect(screen.getByText("future.event")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "完整调用链（1）" }));
  await user.click(screen.getByRole("button", { name: "原始事件（1）" }));
  await user.click(
    screen.getByRole("button", { name: "事件 2 · future.event" }),
  );
  const evidence = screen.getByRole("region", {
    name: "事件 2 · future.event",
  });
  expect(within(evidence).queryByText(/未知协议原文/)).not.toBeInTheDocument();
  await user.click(
    within(evidence).getByRole("button", { name: "展开 payload" }),
  );
  expect(within(evidence).getByText(/未知协议原文/)).toBeVisible();
  await user.click(within(evidence).getByRole("button", { name: "原文视图" }));
  expect(evidence).toHaveTextContent(/"type"\s*:\s*"future.event"/);
  expect(evidence).toHaveTextContent(/"content"\s*:\s*"未知协议原文"/);
});
it("当前真实步骤默认可见，较早步骤与原始证据按需挂载，切运行重置展开状态", () => {
  const events: AgentEvent[] = [
    {
      id: "1",
      sequence: 1,
      type: "run.status",
      payload: { status: "RUNNING" },
    },
    {
      id: "2",
      sequence: 2,
      type: "model.attempt.started",
      payload: { call_index: 1 },
    },
    {
      id: "3",
      sequence: 3,
      type: "model.attempt.completed",
      payload: { call_index: 1, elapsed_seconds: 0.25 },
    },
    {
      id: "4",
      sequence: 4,
      type: "tool.started",
      payload: { name: "read_file", tool_call_id: "a" },
    },
    {
      id: "5",
      sequence: 5,
      type: "tool.completed",
      payload: { name: "read_file", tool_call_id: "a" },
    },
    {
      id: "6",
      sequence: 6,
      type: "model.attempt.started",
      payload: { call_index: 2 },
    },
    { id: "7", sequence: 7, type: "approval.required", payload: {} },
  ];
  const view = render(
    <AgentEventTimeline runId="run" events={events} persistedReplies={[]} />,
  );
  const chain = screen.getByRole("region", { name: "响应调用链" });
  expect(within(chain).getByRole("status")).toHaveTextContent("等待人工确认");
  expect(screen.getByText("工具 read_file")).toBeVisible();
  expect(screen.queryByText("运行已开始")).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "原始事件（7）" }),
  ).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "完整调用链（5）" }));
  expect(screen.getByText("运行已开始")).toBeVisible();
  expect(
    within(screen.getByRole("list", { name: "完整调用步骤" })).getByText(
      "0.25 秒",
    ),
  ).toBeVisible();
  expect(
    screen.queryByRole("button", { name: "事件 1 · run.status" }),
  ).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "原始事件（7）" }));
  expect(
    screen.getByRole("button", { name: "事件 1 · run.status" }),
  ).toBeVisible();
  view.rerender(
    <AgentEventTimeline
      runId="another-run"
      events={events}
      persistedReplies={[]}
    />,
  );
  expect(
    screen.getByRole("button", { name: "完整调用链（5）" }),
  ).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByText("运行已开始")).not.toBeInTheDocument();
});
it("重连回放增量不复制当前运行已持久回复，同文的新运行仍显示", () => {
  const events = [event(1, "message.delta", "相同回复")];
  const view = render(
    <AgentEventTimeline
      runId="completed-run"
      events={events}
      persistedReplies={[{ run_id: "completed-run", content: "相同回复" }]}
    />,
  );
  expect(screen.queryByText("相同回复")).not.toBeInTheDocument();
  view.rerender(
    <AgentEventTimeline
      runId="new-run"
      events={events}
      persistedReplies={[{ run_id: "completed-run", content: "相同回复" }]}
    />,
  );
  expect(screen.getByText("相同回复")).toBeVisible();
  view.rerender(
    <AgentEventTimeline
      runId="new-run"
      events={events}
      persistedReplies={[{ content: "相同回复" }]}
    />,
  );
  expect(screen.getByText("相同回复")).toBeVisible();
  view.rerender(
    <AgentEventTimeline
      runId="new-run"
      events={[...events, event(2, "message.completed", "相同回复")]}
      persistedReplies={[{ content: "相同回复" }]}
    />,
  );
  expect(screen.queryByText("相同回复")).not.toBeInTheDocument();
});

it("失败终态的部分回复保留正文并标未完成，不再伪装生成中", () => {
  render(
    <AgentEventTimeline
      runId="run"
      events={[
        event(1, "message.delta", "失败前已经生成的分析"),
        {
          id: "run:2",
          sequence: 2,
          type: "run.status",
          payload: { status: "FAILED" },
        },
      ]}
      persistedReplies={[]}
    />,
  );
  expect(screen.getByText("失败前已经生成的分析")).toBeVisible();
  expect(screen.getByText("回复未完成")).toBeVisible();
  expect(
    screen.getByRole("button", { name: "复制助手消息原文" }),
  ).toBeEnabled();
  expect(document.querySelector(".message--streaming")).toBeNull();
});

it("人工恢复后的新活动状态使未完成正文继续呈现流式状态", () => {
  render(
    <AgentEventTimeline
      runId="run"
      runStatus="RUNNING"
      events={[
        {
          id: "run:1",
          sequence: 1,
          type: "run.status",
          payload: { status: "WAITING_APPROVAL" },
        },
        event(2, "message.delta", "恢复后的正文"),
      ]}
      persistedReplies={[]}
    />,
  );
  expect(screen.queryByText("回复未完成")).not.toBeInTheDocument();
  expect(
    screen.getByRole("button", { name: "回复生成中，完成后可复制" }),
  ).toBeDisabled();
});

it("正文独立投影保留完成事实，截断预览明确提示且不能冒充完整原文复制", () => {
  const view = render(
    <AgentEventTimeline
      runId="run"
      events={[]}
      reply={{
        runId: "run",
        content: "保留的前段",
        completed: true,
        truncated: true,
      }}
      persistedReplies={[]}
    />,
  );
  expect(screen.getByText("保留的前段")).toBeVisible();
  expect(
    screen.getByText("回复较长，当前预览仅显示前面的内容。"),
  ).toBeVisible();
  expect(
    screen.getByRole("button", { name: "复制当前回复预览" }),
  ).toBeEnabled();
  expect(document.querySelector(".message--streaming")).toBeNull();
  view.rerender(
    <AgentEventTimeline
      runId="run"
      events={[]}
      reply={{
        runId: "other-run",
        content: "其他运行正文",
        completed: false,
        truncated: false,
      }}
      persistedReplies={[]}
    />,
  );
  expect(screen.queryByText("其他运行正文")).not.toBeInTheDocument();
});
