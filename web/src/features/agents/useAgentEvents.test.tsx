/** 切换运行时独立取消旧订阅，传输层迟到的响应和分块均不能污染新会话。 */
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { useAgentEvents } from "./useAgentEvents";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function deferred<Value>() {
  let resolve: (value: Value) => void = () => undefined;
  const promise = new Promise<Value>((accept) => {
    resolve = accept;
  });
  return { promise, resolve };
}

function eventChunk(content: string, runId: string) {
  return new TextEncoder().encode(
    `data: ${JSON.stringify({
      id: `${runId}:1`,
      sequence: 1,
      type: "message.delta",
      payload: { content },
    })}\n\n`,
  );
}

it("旧 fetch 在取消后才返回时关闭其响应体，不标记新运行已连接", async () => {
  const first = deferred<Response>();
  const second = deferred<Response>();
  const cancel = vi.fn();
  const requests = vi
    .fn()
    .mockReturnValueOnce(first.promise)
    .mockReturnValueOnce(second.promise);
  vi.stubGlobal("fetch", requests);
  const { result, rerender } = renderHook(
    ({ runId }) => useAgentEvents(runId),
    { initialProps: { runId: "first" } },
  );
  rerender({ runId: "second" });
  await act(async () => {
    first.resolve(new Response(new ReadableStream({ cancel })));
  });
  expect(cancel).toHaveBeenCalledOnce();
  expect(result.current.connected).toBe(false);
  expect(result.current.events).toEqual([]);
  expect(requests).toHaveBeenCalledTimes(2);
});

it("旧 read 在切换后交付分块时丢弃，只展示新运行事件", async () => {
  let oldStream: ReadableStreamDefaultController<Uint8Array> | undefined;
  let newStream: ReadableStreamDefaultController<Uint8Array> | undefined;
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          new ReadableStream<Uint8Array>({
            start(controller) {
              oldStream = controller;
            },
          }),
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          new ReadableStream<Uint8Array>({
            start(controller) {
              newStream = controller;
            },
          }),
        ),
      ),
  );
  const { result, rerender, unmount } = renderHook(
    ({ runId }) => useAgentEvents(runId),
    { initialProps: { runId: "first" } },
  );
  await waitFor(() => expect(result.current.connected).toBe(true));
  rerender({ runId: "second" });
  await waitFor(() => expect(result.current.connected).toBe(true));
  await act(async () => {
    oldStream?.enqueue(eventChunk("旧运行回复", "first"));
    newStream?.enqueue(eventChunk("新运行回复", "second"));
  });
  expect(result.current.events.map((event) => event.payload.content)).toEqual([
    "新运行回复",
  ]);
  unmount();
  oldStream?.close();
  newStream?.close();
});
