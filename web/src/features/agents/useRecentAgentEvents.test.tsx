/** 最近调用链只作有界展示，不能让终态释放或上下文切换改变SSE生命周期。 */
import { cleanup, renderHook } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { AgentDefaults, type AgentEvent } from "./types";
import { useRecentAgentEvents } from "./useRecentAgentEvents";

afterEach(cleanup);

function event(runId: string, sequence: number): AgentEvent {
  return {
    id: `${runId}:${sequence}`,
    sequence,
    type: "model.attempt.started",
    payload: { call_index: sequence },
  };
}

function options(
  overrides: Partial<Parameters<typeof useRecentAgentEvents>[0]> = {},
) {
  return {
    identityKey: "tenant:user:thread-a:read",
    runId: "run-a",
    events: [event("run-a", 1)],
    enabled: true,
    ...overrides,
  };
}

it("active_run_id释放导致流清空后仍保留最近已观察链，空重绘不清除证据", () => {
  const { result, rerender } = renderHook(useRecentAgentEvents, {
    initialProps: options(),
  });
  expect(result.current.events).toEqual([event("run-a", 1)]);
  rerender(options({ events: [] }));
  expect(result.current.runId).toBe("run-a");
  expect(result.current.events).toEqual([event("run-a", 1)]);
  rerender(options({ events: [] }));
  expect(result.current.events).toHaveLength(1);
});

it("释放占用前最后一批终态按已观察run身份保留，不把已完成链留成进行中", () => {
  const { result, rerender } = renderHook(useRecentAgentEvents, {
    initialProps: options(),
  });
  const completed: AgentEvent = {
    id: "run-a:2",
    sequence: 2,
    type: "run.status",
    payload: { id: "run-a", status: "SUCCEEDED" },
  };
  rerender(options({ events: [event("run-a", 1), completed] }));
  rerender(options({ events: [] }));
  expect(result.current.events.at(-1)).toEqual(completed);
});

it("新运行首帧仍携带旧流时立即隐藏旧链，只接纳真实运行ID一致的事件", () => {
  const { result, rerender } = renderHook(useRecentAgentEvents, {
    initialProps: options(),
  });
  rerender(options({ runId: "run-b" }));
  expect(result.current.runId).toBe("run-b");
  expect(result.current.events).toEqual([]);
  rerender(
    options({
      runId: "run-b",
      events: [event("run-a", 1), event("run-b", 1)],
    }),
  );
  expect(result.current.events).toEqual([event("run-b", 1)]);
  rerender(options({ runId: "run-b", events: [] }));
  expect(result.current.events).toEqual([event("run-b", 1)]);
});

it("切换线程或身份清掉单次缓存，返回旧上下文不会复活旧缓存", () => {
  const { result, rerender } = renderHook(useRecentAgentEvents, {
    initialProps: options(),
  });
  rerender(
    options({
      identityKey: "tenant:user:thread-b:read",
      runId: "",
      events: [],
    }),
  );
  expect(result.current.events).toEqual([]);
  rerender(options({ events: [] }));
  expect(result.current.events).toEqual([]);
  rerender(options());
  expect(result.current.events).toHaveLength(1);
  rerender(options({ identityKey: "tenant:user-b:thread-a:read", events: [] }));
  expect(result.current.events).toEqual([]);
  rerender(options({ events: [] }));
  expect(result.current.events).toEqual([]);
});

it("冻结或读取权限失效立即隐藏并清理，恢复后不使用已丢弃缓存", () => {
  const { result, rerender } = renderHook(useRecentAgentEvents, {
    initialProps: options(),
  });
  rerender(options({ enabled: false }));
  expect(result.current).toEqual({ runId: "", events: [] });
  rerender(options({ events: [] }));
  expect(result.current.events).toEqual([]);
});

it("身份世代变化仍带同Run非空旧批时保守隔离，只有新Run可接纳展示", () => {
  const stale = [event("run-a", 1)];
  const { result, rerender } = renderHook(useRecentAgentEvents, {
    initialProps: options({ events: stale }),
  });
  const newIdentity = "tenant:user-b:thread-a:read";
  rerender(options({ identityKey: newIdentity, events: stale }));
  expect(result.current).toEqual({ runId: "", events: [] });
  rerender(options({ identityKey: newIdentity, events: [event("run-a", 2)] }));
  expect(result.current.events).toEqual([]);
  rerender(
    options({
      identityKey: newIdentity,
      runId: "run-b",
      events: [event("run-b", 1)],
    }),
  );
  expect(result.current.events).toEqual([event("run-b", 1)]);
});

it("同ID合成终态更新快照后流清空，保留最后writer_stopped事实", () => {
  const status: AgentEvent = {
    id: "run-a:2:status:SUCCEEDED",
    sequence: 2,
    type: "run.status",
    payload: { id: "run-a", status: "SUCCEEDED", writer_stopped: false },
  };
  const { result, rerender } = renderHook(useRecentAgentEvents, {
    initialProps: options({ events: [status] }),
  });
  const stopped = {
    ...status,
    payload: { ...status.payload, writer_stopped: true },
  };
  rerender(options({ events: [stopped] }));
  rerender(options({ events: [] }));
  expect(result.current.events).toEqual([stopped]);
});

it("最多保留现有500事件预算且等价事件数组不会触发无界更新", () => {
  const events = Array.from(
    { length: AgentDefaults.maxEvents + 2 },
    (_, index) => event("run-a", index + 1),
  );
  const { result, rerender } = renderHook(useRecentAgentEvents, {
    initialProps: options({ events }),
  });
  expect(result.current.events).toHaveLength(AgentDefaults.maxEvents);
  expect(result.current.events[0].sequence).toBe(3);
  rerender(options({ events: [...events] }));
  rerender(options({ events: [] }));
  expect(result.current.events).toHaveLength(AgentDefaults.maxEvents);
  expect(result.current.events.at(-1)?.sequence).toBe(502);
});

it("正文与事件同属当前run，空批保留正文，旧run正文与权限变化不泄露", () => {
  const reply = {
    runId: "run-a",
    content: "独立正文",
    completed: false,
    truncated: false,
  };
  const { result, rerender } = renderHook(useRecentAgentEvents, {
    initialProps: options({ reply }),
  });
  expect(result.current.reply).toBe(reply);
  rerender(options({ events: [], reply: undefined }));
  expect(result.current.reply).toBe(reply);
  rerender(options({ runId: "run-b", events: [event("run-b", 1)], reply }));
  expect(result.current.reply).toBeUndefined();
  const nextReply = { ...reply, runId: "run-b", content: "新运行正文" };
  rerender(
    options({ runId: "run-b", events: [event("run-b", 1)], reply: nextReply }),
  );
  expect(result.current.reply).toBe(nextReply);
  rerender(
    options({
      runId: "run-b",
      events: [event("run-b", 1)],
      reply: nextReply,
      enabled: false,
    }),
  );
  expect(result.current.reply).toBeUndefined();
  rerender(
    options({ runId: "run-b", events: [event("run-b", 1)], reply: nextReply }),
  );
  expect(result.current.reply).toBeUndefined();
});
