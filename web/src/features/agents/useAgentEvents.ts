/** 每个运行独占 SSE、正文快照和续读游标；身份切换取消传输及所有未提交批次。 */
import { useEffect, useMemo, useState } from "react";
import { api, errorMessage } from "../../api/client";
import { AgentDefaults } from "./types";
import { EventDecoder } from "./eventStream";
import {
  AgentEventProjection,
  AgentReplySource,
  type AgentEventSnapshot,
} from "./agentEventProjection";

function retryDelay(attempt: number): number {
  const delays = AgentDefaults.reconnectDelaysMs;
  const last = delays.length - 1;
  const jitter = (Math.random() * 2 - 1) * AgentDefaults.jitter;
  return Math.min(
    delays[last],
    Math.round(delays[Math.min(attempt, last)] * (1 + jitter)),
  );
}

export function useAgentEvents(runId: string, refreshKey = 0) {
  const subscription = useMemo(
    () => ({
      runId,
      refreshKey,
      source: new AgentReplySource(),
      historicalTerminal: false,
    }),
    [runId, refreshKey],
  );
  const [projection, setProjection] = useState<{
    subscription: typeof subscription;
    snapshot: AgentEventSnapshot;
  }>();
  const [error, setError] = useState("");
  const [connected, setConnected] = useState(false);
  const [exhausted, setExhausted] = useState(false);
  useEffect(() => {
    const projection = new AgentEventProjection(runId);
    setProjection({ subscription, snapshot: projection.snapshot });
    setError("");
    setConnected(false);
    setExhausted(false);
    if (!runId) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let batch: ReturnType<typeof setTimeout> | undefined;
    let finished = false;
    let pending = false;
    let needsParent = false;
    let receiving = false;
    let lastFlush = -Infinity;
    let retries = 0;
    let waiting = false;
    let paused = document.hidden;
    let eof = false;

    // 首包立即可见，连续增量仅在窗口末提交；状态与完成事件在整包消费完后立即刷新。
    function flush() {
      clearTimeout(batch);
      batch = undefined;
      if (!pending || controller.signal.aborted) return;
      lastFlush = performance.now();
      const subscribed = subscription.source.publish(
        projection.currentReply,
        receiving,
      );
      if (!subscribed || needsParent)
        setProjection({ subscription, snapshot: projection.snapshot });
      needsParent = pending = false;
    }

    function resume() {
      clearTimeout(timer);
      timer = undefined;
      if (!waiting || document.hidden || controller.signal.aborted || finished)
        return;
      waiting = false;
      // REST 可能在空历史流 EOF 后才返回，排期到点前再次检查。
      if (eof && subscription.historicalTerminal) return;
      retries++;
      void connect();
    }
    function visibilityChanged() {
      if (paused === document.hidden) return;
      paused = document.hidden;
      if (waiting) resume();
    }
    function retry() {
      if (finished || (eof && subscription.historicalTerminal)) return;
      if (retries >= AgentDefaults.reconnectAttempts) {
        setExhausted(true);
        setError(
          (previous) => previous || "事件流已断开，自动重连次数已用尽。",
        );
        return;
      }
      waiting = true;
      if (!document.hidden) timer = setTimeout(resume, retryDelay(retries));
    }

    async function connect() {
      eof = false;
      lastFlush = -Infinity;
      try {
        const headers = new Headers({ Accept: "text/event-stream" });
        if (projection.cursor) headers.set("Last-Event-ID", projection.cursor);
        const response = await api.authenticatedFetch(
          `/agent-runs/${runId}/events`,
          { headers, signal: controller.signal },
        );
        if (controller.signal.aborted) {
          await response.body?.cancel();
          return;
        }
        if (!response.ok || !response.body) {
          finished = AgentDefaults.fatalStreamStatuses.has(response.status);
          await response.body?.cancel();
          throw new Error(`事件流连接失败（HTTP ${response.status}）`);
        }
        setConnected(true);
        setError("");
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        const frames = new EventDecoder();
        try {
          while (!controller.signal.aborted) {
            const chunk = await reader.read();
            if (controller.signal.aborted) break;
            if (chunk.done) {
              eof = true;
              if (subscription.historicalTerminal) finished = true;
              break;
            }
            for (const event of frames.push(
              decoder.decode(chunk.value, { stream: true }),
            )) {
              if (!projection.accept(event)) continue;
              pending = true;
              const delta = event.type === "message.delta";
              if (!delta) needsParent = true;
              receiving = delta;
              if (event.type === "run.status")
                finished = AgentDefaults.streamStopStates.has(
                  String(event.payload.status),
                );
            }
            if (!pending) continue;
            const remaining =
              AgentDefaults.projectionWindowMs -
              (performance.now() - lastFlush);
            if (needsParent || remaining <= 0) flush();
            else batch ??= setTimeout(flush, remaining);
          }
        } finally {
          reader.releaseLock();
        }
      } catch (cause) {
        if (!controller.signal.aborted) setError(errorMessage(cause));
      } finally {
        if (!controller.signal.aborted) {
          flush();
          setConnected(false);
          retry();
        }
      }
    }
    document.addEventListener("visibilitychange", visibilityChanged);
    void connect();
    return () => {
      controller.abort();
      clearTimeout(timer);
      clearTimeout(batch);
      document.removeEventListener("visibilitychange", visibilityChanged);
    };
  }, [runId, subscription]);
  const current =
    projection?.subscription === subscription ? projection.snapshot : undefined;
  return {
    events: current?.events ?? [],
    callChainEvents: current?.callChainEvents,
    reply: current?.reply,
    source: subscription.source,
    setHistoricalTerminal(terminal: boolean) {
      subscription.historicalTerminal = terminal;
    },
    error,
    connected,
    exhausted,
  };
}
