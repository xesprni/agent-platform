/** 读取当前展示运行；只有权威 active_run_id 参与占用、取消与恢复，历史回放只读。 */
import { useCallback, useEffect, useLayoutEffect, useRef } from "react";
import { z } from "zod";
import { api } from "../../api/client";
import { scheduleVisibleTimeout } from "../../hooks/scheduleVisibleTimeout";
import { useRequest } from "../../hooks/useRequest";
import { agentRunSchema } from "./types";
import { useAgentEvents } from "./useAgentEvents";

const conversationRunSchema = agentRunSchema.extend({
  writer_stopped: z.boolean(),
  trace_id: z.string().nullish(),
  request_trace_id: z.string().nullish(),
  error: z
    .object({ code: z.string(), message: z.string() })
    .nullable()
    .optional(),
});
class ConversationRunState {
  static readonly stopPollIntervalMs = 1000;
  static readonly stopPollMaxAttempts = 30;
  static readonly waiting = "WAITING_APPROVAL";
  static readonly terminal = new Set([
    "SUCCEEDED",
    "FAILED",
    "CANCELLED",
    "TIMED_OUT",
    "INTERRUPTED",
  ]);
}

interface ConversationRunOptions {
  /** 活动运行优先，否则使用服务端投影的最近历史运行。 */
  runId: string;
  /** 服务端当前占用；历史运行不因读取失败或加载中而重新占用会话。 */
  activeRunId: string;
  refreshKey: number;
  onSettled: () => void;
}

export function useConversationRun({
  runId,
  activeRunId,
  refreshKey,
  onSettled,
}: ConversationRunOptions) {
  const stopPoll = useRef({ key: "", attempts: 0 });
  const settledRunId = useRef("");
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        runId
          ? api.request(`/agent-runs/${runId}`, conversationRunSchema, {
              signal,
            })
          : Promise.resolve(null),
      [runId],
    ),
  );
  const stream = useAgentEvents(runId, refreshKey);
  const statusEvent = (stream.callChainEvents ?? stream.events)
    .filter(
      (event) =>
        event.type === "run.status" &&
        (event.payload.id === runId || event.id.startsWith(`${runId}:`)),
    )
    .at(-1);
  const reload = query.reload;
  useEffect(() => {
    if (statusEvent) reload();
  }, [statusEvent, reload]);
  const current =
    !query.loading && query.data?.id === runId ? query.data : null;
  const terminal = current
    ? ConversationRunState.terminal.has(current.status)
    : false;
  useLayoutEffect(() => {
    stream.setHistoricalTerminal?.(runId !== activeRunId && terminal);
  }, [stream, runId, activeRunId, terminal]);
  useEffect(() => {
    if (!current || runId !== activeRunId) return;
    // 每次暂停及最终停写分别计数，前一批等候不会耗尽下一批的重读额度。
    const pollKey = `${runId}:${current.status}:${current.pending_approval?.attempt ?? ""}`;
    if (stopPoll.current.key !== pollKey)
      stopPoll.current = { key: pollKey, attempts: 0 };
    if (terminal && current.writer_stopped) {
      if (settledRunId.current !== runId) {
        settledRunId.current = runId;
        onSettled();
      }
      return;
    }
    // SSE 先关闭而 writer.finally 尚未提交时，有限重读权威状态，不能推断已释放。
    if (
      current.writer_stopped ||
      (!terminal && current.status !== ConversationRunState.waiting) ||
      stopPoll.current.attempts >= ConversationRunState.stopPollMaxAttempts
    )
      return;
    return scheduleVisibleTimeout(() => {
      stopPoll.current.attempts += 1;
      reload();
    }, ConversationRunState.stopPollIntervalMs);
  }, [current, terminal, runId, activeRunId, reload, onSettled]);
  const currentIsActive = Boolean(activeRunId && current?.id === activeRunId);
  // 重读期间保留同一批卡片及其输入。按钮仍以最新查询完成后的停写事实为准。
  const waitingRun =
    activeRunId &&
    query.data?.id === activeRunId &&
    query.data.status === ConversationRunState.waiting
      ? query.data
      : null;
  return {
    query,
    stream,
    current,
    waitingRun,
    // 终态仍可能存在尚未退出的 writer，未确认停写前不能发送下一条消息。
    busy:
      Boolean(activeRunId) &&
      !(currentIsActive && terminal && current?.writer_stopped),
    cancellable: currentIsActive && !terminal,
    stopping:
      currentIsActive &&
      current?.status === "CANCELLED" &&
      !current.writer_stopped,
    resumable:
      currentIsActive &&
      !query.error &&
      current?.status === ConversationRunState.waiting &&
      current.writer_stopped,
  };
}
