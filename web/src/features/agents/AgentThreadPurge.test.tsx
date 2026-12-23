/** 不执行真实清理：覆盖明确确认、服务端进度与自动轮询上限。 */
import { AgentConversationSettings } from "./AgentConversationSettings";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { AgentThreadPurge } from "./AgentThreadPurge";
import { ThreadPurgeLimits } from "./useThreadPurge";
let state: "ACTIVE" | "PURGING" | "PURGED";
const posts: unknown[] = [];
let reads: number;
const frozen = vi.fn();
function purgeResponse(): Response {
  return Response.json({
    thread_id: "thread-a",
    state,
    phase:
      state === "ACTIVE" ? null : state === "PURGING" ? "EXTERNAL" : "DONE",
    requested_at: state === "ACTIVE" ? null : "2026-10-23T00:00:00Z",
    completed_at: state === "PURGED" ? "2026-10-23T00:00:01Z" : null,
    error_code: null,
    retains_business_evidence: true,
  });
}
beforeEach(() => {
  state = "ACTIVE";
  posts.length = 0;
  reads = 0;
  frozen.mockClear();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (_input: string, options?: RequestInit) => {
      if (options?.method === "POST") {
        posts.push(JSON.parse(String(options.body)));
        state = "PURGING";
      } else reads += 1;
      return purgeResponse();
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});
function mount(canRequest = true) {
  render(
    <AgentThreadPurge
      threadId="thread-a"
      canRequest={canRequest}
      onFrozen={frozen}
    />,
  );
  fireEvent.click(screen.getByText("会话状态清理"));
}
it("必须填写原因并明确确认才发送，接受后等待服务端完成状态", async () => {
  mount();
  const submit = await screen.findByRole("button", {
    name: "确认不可逆清理会话状态",
  });
  expect(submit).toBeDisabled();
  fireEvent.change(screen.getByLabelText("清理原因（至少 5 字）"), {
    target: { value: "清理测试会话内容" },
  });
  expect(submit).toBeDisabled();
  fireEvent.click(screen.getByRole("checkbox"));
  expect(submit).toBeEnabled();
  expect(posts).toHaveLength(0);
  fireEvent.click(submit);
  await screen.findByText("清理中");
  expect(posts).toEqual([{ confirmed: true, reason: "清理测试会话内容" }]);
  expect(frozen).toHaveBeenCalledWith("PURGING");
  expect(screen.queryByText("已清理")).not.toBeInTheDocument();
  expect(screen.getByText(/审核及审计证据仍然保留/)).toBeInTheDocument();
  state = "PURGED";
  await waitFor(() => expect(screen.getByText("已清理")).toBeInTheDocument(), {
    timeout: 2500,
  });
  expect(frozen).toHaveBeenCalledWith("PURGED");
});
it("无清理能力或存在活动运行时不显示提交入口", async () => {
  mount(false);
  await screen.findByText("启用");
  expect(
    screen.queryByRole("button", { name: "确认不可逆清理会话状态" }),
  ).not.toBeInTheDocument();
  expect(posts).toHaveLength(0);
});
it("重新进入已冻结会话时只读进度并通知父页面停止读取消息", async () => {
  state = "PURGING";
  mount();
  await screen.findByText("清理中");
  expect(frozen).toHaveBeenCalledWith("PURGING");
  expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
  expect(posts).toHaveLength(0);
});
it("自动轮询有上限且卸载取消定时器，不反复发起删除请求", async () => {
  vi.useFakeTimers();
  state = "PURGING";
  mount();
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0);
  });
  for (
    let index = 0;
    index < ThreadPurgeLimits.maxPollAttempts + 2;
    index += 1
  ) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ThreadPurgeLimits.pollIntervalMs);
    });
  }
  expect(reads).toBe(ThreadPurgeLimits.maxPollAttempts + 1);
  expect(screen.getByText(/自动轮询已达到上限/)).toBeInTheDocument();
  expect(posts).toHaveLength(0);
  cleanup();
  await vi.advanceTimersByTimeAsync(ThreadPurgeLimits.pollIntervalMs * 2);
  expect(reads).toBe(ThreadPurgeLimits.maxPollAttempts + 1);
});

it("设置抽屉关闭后不请求清理进度，重开同会话恢复且沿用原轮询预算", async () => {
  vi.useFakeTimers();
  state = "PURGING";
  const advance = (ms: number) =>
    act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  render(
    <AgentConversationSettings
      profileRevision={1}
      activitySummary="已冻结"
      messageDirty={false}
      settingsDirty={false}
      contextKey="thread-a"
    >
      <AgentThreadPurge
        threadId="thread-a"
        canRequest={false}
        onFrozen={frozen}
      />
    </AgentConversationSettings>,
  );
  const settings = screen.getByRole("button", { name: "会话与设置" });
  expect(reads).toBe(0);
  fireEvent.click(settings);
  await advance(0);
  expect(reads).toBe(1);
  await advance(ThreadPurgeLimits.pollIntervalMs);
  expect(reads).toBe(2);
  fireEvent.click(screen.getByRole("button", { name: "关闭侧栏" }));
  await advance(
    ThreadPurgeLimits.pollIntervalMs * (ThreadPurgeLimits.maxPollAttempts + 1),
  );
  expect(reads).toBe(2);
  fireEvent.click(settings);
  await advance(0);
  expect(reads).toBe(2);
  for (let index = 0; index < ThreadPurgeLimits.maxPollAttempts; index++)
    await advance(ThreadPurgeLimits.pollIntervalMs);
  expect(reads).toBe(ThreadPurgeLimits.maxPollAttempts + 1);
  expect(posts).toHaveLength(0);
});

it("关闭后迟到的清理结果立即冻结会话，关联目录等重新展开才刷新", async () => {
  const refreshThreads = vi.fn();
  state = "PURGING";
  const result = purgeResponse();
  let complete: (response: Response) => void = () => {
    throw new Error("未发起进度读取");
  };
  const progress = vi.fn(
    () =>
      new Promise<Response>((resolve) => {
        complete = resolve;
      }),
  );
  vi.stubGlobal("fetch", progress);
  render(
    <AgentConversationSettings
      profileRevision={1}
      activitySummary="已有会话"
      messageDirty={false}
      settingsDirty={false}
      contextKey="thread-a"
    >
      <AgentThreadPurge
        threadId="thread-a"
        canRequest={false}
        onFrozen={frozen}
        onRefreshThreads={refreshThreads}
      />
    </AgentConversationSettings>,
  );
  const settings = screen.getByRole("button", { name: "会话与设置" });
  fireEvent.click(settings);
  await waitFor(() => expect(progress).toHaveBeenCalledOnce());
  fireEvent.click(screen.getByRole("button", { name: "关闭侧栏" }));
  await act(async () => complete(result));
  await waitFor(() => expect(frozen).toHaveBeenCalledWith("PURGING"));
  expect(refreshThreads).not.toHaveBeenCalled();
  expect(progress).toHaveBeenCalledOnce();
  fireEvent.click(settings);
  expect(refreshThreads).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByRole("button", { name: "关闭侧栏" }));
  fireEvent.click(settings);
  expect(refreshThreads).toHaveBeenCalledOnce();
});
