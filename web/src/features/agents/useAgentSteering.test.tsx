/** 纠正接受不等于生效；独立运行身份、未知幂等提交与离页读取取消共同保护输入。 */
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { AgentEvent } from "./types";
import { useAgentSteering } from "./useAgentSteering";
import type { AgentSteering } from "./agentSteering";

const input = { content: "请先核对余额", idempotency_key: "correction-key" };
const entry: AgentSteering = {
  id: "message-a",
  run_id: "run-a",
  content: input.content,
  status: "queued",
  created_at: "2026-10-30T00:00:00Z",
};
function options(
  overrides: Partial<Parameters<typeof useAgentSteering>[0]> = {},
): Parameters<typeof useAgentSteering>[0] {
  return {
    scopeKey: "tenant:user:thread:run-a",
    runId: "run-a",
    canRead: true,
    canExecute: true,
    canSubmit: true,
    events: [],
    onChanged: vi.fn(),
    ...overrides,
  };
}
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("受理后读取queued，应用事件才刷新为已加入；重挂载恢复同一权威状态", async () => {
  let records: AgentSteering[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.method === "POST") {
        records = [entry];
        return Response.json(entry);
      }
      return Response.json({ items: records, total: records.length });
    }),
  );
  const onChanged = vi.fn();
  const base = options({ onChanged });
  const view = renderHook((props) => useAgentSteering(props), {
    initialProps: base,
  });
  await waitFor(() => expect(view.result.current.query.loading).toBe(false));
  await act(() => view.result.current.send(input));
  await waitFor(() =>
    expect(view.result.current.items[0]?.status).toBe("queued"),
  );
  expect(view.result.current.locked).toBe(false);
  records = [{ ...entry, status: "applied" }];
  const applied: AgentEvent = {
    id: "run-a:9",
    sequence: 9,
    type: "message.steering.applied",
    payload: { through_sequence: 7 },
  };
  view.rerender({ ...base, events: [applied] });
  await waitFor(() =>
    expect(view.result.current.items[0]?.status).toBe("applied"),
  );
  expect(onChanged).toHaveBeenCalled();
  view.unmount();
  const restored = renderHook(() => useAgentSteering(base));
  await waitFor(() =>
    expect(restored.result.current.items[0]?.status).toBe("applied"),
  );
});

it("未知响应冻结原请求；即使运行已结束，核验仍使用原键原文", async () => {
  const bodies: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.method !== "POST")
        return Response.json({ items: [], total: 0 });
      bodies.push(String(init.body));
      if (bodies.length === 1) throw new Error("响应断开");
      return Response.json({ ...entry, status: "not_applied" });
    }),
  );
  const base = options();
  const view = renderHook((props) => useAgentSteering(props), {
    initialProps: base,
  });
  await act(async () => {
    await expect(view.result.current.send(input)).rejects.toThrow("响应断开");
  });
  expect(view.result.current.locked).toBe(true);
  expect(view.result.current.retryable).toBe(true);
  view.rerender({ ...base, canSubmit: false });
  await act(() =>
    view.result.current.send({
      content: "不能替换原文",
      idempotency_key: "new-key",
    }),
  );
  expect(bodies).toEqual([JSON.stringify(input), JSON.stringify(input)]);
  expect(view.result.current.locked).toBe(false);
});

it("运行已结束的明确拒绝解锁保稿；无执行权限不发送请求", async () => {
  const fetcher = vi.fn(async (_url: string, init?: RequestInit) =>
    init?.method === "POST"
      ? Response.json(
          {
            error: {
              code: "AGENT_STEERING_CLOSED",
              message: "当前运行不再接受纠正",
            },
          },
          { status: 409 },
        )
      : Response.json({ items: [], total: 0 }),
  );
  vi.stubGlobal("fetch", fetcher);
  const base = options();
  const view = renderHook((props) => useAgentSteering(props), {
    initialProps: base,
  });
  await act(async () => {
    await expect(view.result.current.send(input)).rejects.toThrow();
  });
  expect(view.result.current.locked).toBe(false);
  const writes = () =>
    fetcher.mock.calls.filter((call) => call[1]?.method === "POST").length;
  expect(writes()).toBe(1);
  view.rerender({ ...base, canExecute: false });
  await act(async () => {
    await expect(view.result.current.send(input)).rejects.toThrow(
      "对话上下文已变化",
    );
  });
  expect(writes()).toBe(1);
});

it("切换运行丢弃旧读取和事件；卸载只取消读取，不调用运行取消", async () => {
  let release: (value: Response) => void = () => {};
  const late = new Promise<Response>((resolve) => {
    release = resolve;
  });
  const reads: { url: string; signal?: AbortSignal | null }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit) => {
      reads.push({ url, signal: init?.signal });
      return url.includes("run-a")
        ? late
        : Promise.resolve(Response.json({ items: [], total: 0 }));
    }),
  );
  const base = options();
  const view = renderHook((props) => useAgentSteering(props), {
    initialProps: base,
  });
  await waitFor(() => expect(reads.length).toBe(1));
  view.rerender({
    ...base,
    scopeKey: "tenant:user:thread:run-b",
    runId: "run-b",
    events: [
      {
        id: "run-a:8",
        sequence: 8,
        type: "message.steering.queued",
        payload: { message_id: "old" },
      },
    ],
  });
  await waitFor(() => expect(view.result.current.query.loading).toBe(false));
  release(Response.json({ items: [entry], total: 1 }));
  await act(async () => {
    await late;
  });
  expect(view.result.current.items).toEqual([]);
  expect(reads[0].signal?.aborted).toBe(true);
  view.unmount();
  expect(reads.every((read) => read.url.endsWith("/steering"))).toBe(true);
  expect(reads.at(-1)?.signal?.aborted).toBe(true);
});
