/** 用真实 ReadableStream 和虚拟时钟验证合批、重连预算与可见性切换。 */
import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useAgentEvents } from "./useAgentEvents";
import { useConversationRun } from "./useConversationRun";

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(Math, "random").mockReturnValue(0.5);
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});
async function advance(ms = 0) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

it("同包只发布一次，连续包合批，终态提前刷新且切运行清除旧批次", async () => {
  let controller: ReadableStreamDefaultController<Uint8Array>;
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(
      new Response(
        new ReadableStream({
          start(source) {
            controller = source;
          },
        }),
      ),
    )
    .mockResolvedValue(new Response(""));
  vi.stubGlobal("fetch", fetch);
  const { result, rerender } = renderHook((id: string) => useAgentEvents(id), {
    initialProps: "run",
  });
  await advance();
  const publish = vi.spyOn(result.current.source, "publish");
  const send = async (...sequences: number[]) =>
    act(async () => {
      controller.enqueue(
        new TextEncoder().encode(
          sequences
            .map(
              (sequence) =>
                "data: " +
                JSON.stringify({
                  id: "run:" + sequence,
                  sequence,
                  type: sequence === 6 ? "run.status" : "message.delta",
                  payload:
                    sequence === 6
                      ? { status: "FAILED" }
                      : { content: String(sequence) },
                }) +
                "\n\n",
            )
            .join(""),
        ),
      );
    });
  await send(1, 2);
  const chain = result.current.callChainEvents;
  await send(3);
  await send(4);
  expect(publish).toHaveBeenCalledOnce();
  await advance(50);
  expect(result.current.reply?.content).toBe("1234");
  expect(result.current.callChainEvents).toBe(chain);
  await send(5, 6);
  expect(publish).toHaveBeenCalledTimes(3);
  expect(result.current.reply?.content).toBe("12345");
  await send(7);
  rerender("new");
  await advance(100);
  expect(result.current.events).toEqual([]);
  expect(publish).toHaveBeenCalledTimes(3);
});

it("空流逐级退避并在十次后停止，手动刷新恢复", async () => {
  const fetch = vi.fn(async () => new Response(""));
  vi.stubGlobal("fetch", fetch);
  const { result, rerender } = renderHook(
    (key: number) => useAgentEvents("run", key),
    { initialProps: 0 },
  );
  await advance();
  const delays = [
    1500, 3000, 6000, 12000, 30000, 30000, 30000, 30000, 30000, 30000,
  ];
  for (const [index, delay] of delays.entries()) {
    await advance(delay - 1);
    expect(fetch).toHaveBeenCalledTimes(index + 1);
    await advance(1);
  }
  await advance(60000);
  expect(fetch).toHaveBeenCalledTimes(11);
  expect(result.current.exhausted).toBe(true);
  rerender(1);
  await advance();
  expect(fetch).toHaveBeenCalledTimes(12);
  expect(result.current.exhausted).toBe(false);
});

it.each([400, 401, 403, 404, 410, 422])(
  "HTTP %i 不自动重试",
  async (status) => {
    const fetch = vi.fn(async () => new Response(null, { status }));
    vi.stubGlobal("fetch", fetch);
    const { result } = renderHook(() => useAgentEvents("run"));
    await advance(60000);
    expect(result.current.error).toContain(String(status));
    expect(fetch).toHaveBeenCalledOnce();
  },
);

it("掉线退避中进入后台暂停，恢复只重连一次并取消旧排期", async () => {
  const fetch = vi
    .fn()
    .mockRejectedValueOnce(new Error("断线"))
    .mockResolvedValue(new Response(new ReadableStream()));
  vi.stubGlobal("fetch", fetch);
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  renderHook(() => useAgentEvents("run"));
  await advance();
  hidden.mockReturnValue(true);
  document.dispatchEvent(new Event("visibilitychange"));
  await advance(5000);
  expect(fetch).toHaveBeenCalledOnce();
  hidden.mockReturnValue(false);
  document.dispatchEvent(new Event("visibilitychange"));
  document.dispatchEvent(new Event("visibilitychange"));
  await advance(5000);
  expect(fetch).toHaveBeenCalledTimes(2);
});

it("已结束的历史运行正常 EOF 不续读", async () => {
  const fetch = vi.fn(async (url: string) =>
    url.endsWith("/events")
      ? new Response("")
      : Response.json({ id: "run", status: "SUCCEEDED", writer_stopped: true }),
  );
  vi.stubGlobal("fetch", fetch);
  const { result } = renderHook(() =>
    useConversationRun({
      runId: "run",
      activeRunId: "",
      refreshKey: 0,
      onSettled: vi.fn(),
    }),
  );
  await advance();
  expect(result.current.current?.status).toBe("SUCCEEDED");
  await advance(60000);
  expect(fetch).toHaveBeenCalledTimes(2);
});

it.each([
  [0, 1200],
  [1, 1800],
])("抖动随机值 %s 时首次重连等待 %i 毫秒", async (random, delay) => {
  vi.mocked(Math.random).mockReturnValue(random);
  const fetch = vi.fn(async () => new Response(""));
  vi.stubGlobal("fetch", fetch);
  renderHook(() => useAgentEvents("run"));
  await advance(delay - 1);
  expect(fetch).toHaveBeenCalledOnce();
  await advance(1);
  expect(fetch).toHaveBeenCalledTimes(2);
});

it("终态与正文同包到达后正常 EOF 不重连", async () => {
  const events = [
    {
      id: "run:1",
      sequence: 1,
      type: "message.delta",
      payload: { content: "正文" },
    },
    {
      id: "run:2",
      sequence: 2,
      type: "run.status",
      payload: { status: "SUCCEEDED" },
    },
  ];
  const fetch = vi.fn(
    async () =>
      new Response(
        events
          .map((event) => "data: " + JSON.stringify(event) + "\n\n")
          .join(""),
      ),
  );
  vi.stubGlobal("fetch", fetch);
  const { result } = renderHook(() => useAgentEvents("run"));
  await advance(60000);
  expect(result.current.reply?.content).toBe("正文");
  expect(result.current.callChainEvents).toEqual([events[1]]);
  expect(result.current.connected).toBe(false);
  expect(fetch).toHaveBeenCalledOnce();
});
