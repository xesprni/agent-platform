/** 实际订阅、近期缓存与时间线一起验证高频正文，不用事件数组伪造完整回复。 */
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useAgentEvents } from "./useAgentEvents";
import { useRecentAgentEvents } from "./useRecentAgentEvents";
import { AgentEventTimeline } from "./AgentEventTimeline";
import { AgentDefaults, type AgentEvent } from "./types";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

function frame(
  sequence: number,
  content: string,
  type = "message.delta",
): AgentEvent {
  return { id: `run:${sequence}`, sequence, type, payload: { content } };
}

function encode(events: AgentEvent[]): Uint8Array {
  return new TextEncoder().encode(
    events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join(""),
  );
}

function View({
  runId = "run",
  identityKey = "owner",
  enabled = true,
  persisted = false,
}: {
  runId?: string;
  identityKey?: string;
  enabled?: boolean;
  persisted?: boolean;
}) {
  const stream = useAgentEvents(runId);
  const recent = useRecentAgentEvents({
    runId,
    identityKey,
    enabled,
    events: stream.events,
    reply: stream.reply,
  });
  return (
    <>
      <span data-testid="event-count">{recent.events.length}</span>
      <AgentEventTimeline
        runId={recent.runId}
        events={recent.events}
        reply={recent.reply}
        persistedReplies={
          persisted ? [{ run_id: runId, content: "权威最终回复" }] : []
        }
      />
    </>
  );
}

it("600个短片段经真实hook与缓存后仍显示首尾，失败保留正文且切身份立即隐藏", async () => {
  let source: ReadableStreamDefaultController<Uint8Array> | undefined;
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(
      new Response(
        new ReadableStream({
          start(controller) {
            source = controller;
          },
        }),
      ),
    ),
  );
  const view = render(<View />);
  await act(async () => {
    source?.enqueue(
      encode(
        Array.from({ length: 600 }, (_, index) =>
          frame(index + 1, `片段${index + 1} `),
        ),
      ),
    );
  });
  await waitFor(() =>
    expect(screen.getByTestId("event-count")).toHaveTextContent("500"),
  );
  expect(document.querySelector(".message")?.textContent).toContain("片段1 ");
  expect(document.querySelector(".message")?.textContent).toContain("片段600");
  await act(async () => {
    source?.enqueue(
      encode([
        {
          id: "run:601",
          sequence: 601,
          type: "run.status",
          payload: { status: "FAILED" },
        },
      ]),
    );
  });
  expect(screen.getByText("回复未完成")).toBeVisible();
  expect(document.querySelector(".message")?.textContent).toContain("片段1 ");
  view.rerender(<View identityKey="other-owner" />);
  expect(document.querySelector(".message")).toBeNull();
  view.rerender(<View identityKey="owner" />);
  expect(document.querySelector(".message")).toBeNull();
  view.unmount();
  source?.close();
});

it("掉线重连保持游标和完整正文，重复帧不重复显示，最终与持久回复去重", async () => {
  let first: ReadableStreamDefaultController<Uint8Array> | undefined;
  let second: ReadableStreamDefaultController<Uint8Array> | undefined;
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(
      new Response(
        new ReadableStream({
          start(controller) {
            first = controller;
          },
        }),
      ),
    )
    .mockResolvedValueOnce(
      new Response(
        new ReadableStream({
          start(controller) {
            second = controller;
          },
        }),
      ),
    );
  vi.stubGlobal("fetch", fetch);
  const view = render(<View />);
  await act(async () => {
    first?.enqueue(encode([frame(1, "首段"), frame(2, "第二段")]));
  });
  expect(screen.getByText("首段第二段")).toBeVisible();
  vi.useFakeTimers();
  vi.spyOn(Math, "random").mockReturnValue(0.5);
  await act(async () => {
    first?.close();
  });
  await act(async () => {
    await vi.advanceTimersByTimeAsync(AgentDefaults.reconnectMs);
  });
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(new Headers(fetch.mock.calls[1][1].headers).get("Last-Event-ID")).toBe(
    "run:2",
  );
  await act(async () => {
    second?.enqueue(
      encode([frame(1, "首段"), frame(2, "第二段"), frame(3, "第三段")]),
    );
  });
  expect(screen.getByText("首段第二段第三段")).toBeVisible();
  await act(async () => {
    second?.enqueue(encode([frame(4, "权威最终回复", "message.completed")]));
  });
  expect(screen.getByText("权威最终回复")).toBeVisible();
  expect(screen.queryByText("首段第二段第三段")).not.toBeInTheDocument();
  view.rerender(<View persisted />);
  expect(document.querySelector(".message")).toBeNull();
  view.unmount();
  second?.close();
});
