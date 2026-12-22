import { useEffect, useState } from "react";
import { api, errorMessage } from "../../api/client";
import { AgentDefaults } from "./types";
import { EventDecoder } from "./eventStream";
import {
  AgentEventProjection,
  type AgentEventSnapshot,
} from "./agentEventProjection";
/** fetch SSE 可携带 Bearer。掉线按 Last-Event-ID 重连；卸载取消网络与重连定时器。 */
export function useAgentEvents(runId: string, refreshKey = 0) {
  const [projection, setProjection] = useState<{
    runId: string;
    refreshKey: number;
    snapshot: AgentEventSnapshot;
  }>();
  const [error, setError] = useState("");
  const [connected, setConnected] = useState(false);
  useEffect(() => {
    const projection = new AgentEventProjection(runId);
    setProjection({ runId, refreshKey, snapshot: projection.snapshot });
    setError("");
    setConnected(false);
    if (!runId) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let finished = false;
    const connect = async () => {
      try {
        const headers = new Headers({ Accept: "text/event-stream" });
        if (projection.cursor) headers.set("Last-Event-ID", projection.cursor);
        const response = await api.authenticatedFetch(
          `/agent-runs/${runId}/events`,
          { headers, signal: controller.signal },
        );
        // 切换运行后，传输层仍可能交付已排队的响应；不能让旧连接更新新会话。
        if (controller.signal.aborted) {
          await response.body?.cancel();
          return;
        }
        if (!response.ok || !response.body) {
          if (response.status === 401 || response.status === 403)
            finished = true;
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
            // read 等待期间也可能取消；仅在 await 前检查会接纳旧运行的迟到分块。
            if (controller.signal.aborted) break;
            if (chunk.done) break;
            for (const event of frames.push(
              decoder.decode(chunk.value, { stream: true }),
            )) {
              if (!projection.accept(event)) continue;
              setProjection({
                runId,
                refreshKey,
                snapshot: projection.snapshot,
              });
              if (
                event.type === "run.status" &&
                [
                  "SUCCEEDED",
                  "FAILED",
                  "CANCELLED",
                  "TIMED_OUT",
                  "WAITING_APPROVAL",
                  "RECOVERY_PENDING",
                  "INTERRUPTED",
                ].includes(String(event.payload.status))
              )
                finished = true;
            }
          }
        } finally {
          reader.releaseLock();
        }
      } catch (cause) {
        if (!controller.signal.aborted) setError(errorMessage(cause));
      } finally {
        if (!controller.signal.aborted) {
          setConnected(false);
          if (!finished)
            timer = setTimeout(() => void connect(), AgentDefaults.reconnectMs);
        }
      }
    };
    void connect();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [runId, refreshKey]);
  const current =
    projection?.runId === runId && projection.refreshKey === refreshKey
      ? projection.snapshot
      : undefined;
  return {
    events: current?.events ?? [],
    reply: current?.reply,
    error,
    connected,
  };
}
