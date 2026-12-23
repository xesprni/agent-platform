/** 清理仅轮询持久进度；接受请求不代表完成，错误/超限后由用户显式刷新。 */
import { useCallback, useEffect, useRef } from "react";
import { z } from "zod";
import { api } from "../../api/client";
import type { PurgeThreadRequest } from "../../api/requests";
import { useMutation, useRequest } from "../../hooks/useRequest";
const purgeSchema = z.object({
  thread_id: z.string(),
  state: z.enum(["ACTIVE", "PURGING", "PURGED"]),
  phase: z.string().nullable(),
  requested_at: z.string().nullable(),
  completed_at: z.string().nullable(),
  error_code: z.string().nullable(),
  retains_business_evidence: z.literal(true),
});
export type FrozenThreadState = "PURGING" | "PURGED";
export class ThreadPurgeLimits {
  static readonly minReasonLength = 5;
  static readonly maxReasonLength = 2000;
  static readonly pollIntervalMs = 1000;
  static readonly maxPollAttempts = 30;
}
interface Options {
  threadId: string;
  active: boolean;
  onFrozen: (state: FrozenThreadState) => void;
}
export function useThreadPurge({ threadId, onFrozen, active }: Options) {
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(`/agent-threads/${threadId}/purge`, purgeSchema, {
          signal,
        }),
      [threadId],
    ),
  );
  const mutation = useMutation();
  const attempts = useRef(0);
  const refreshPending = useRef(false);
  const visible = useRef(active);
  visible.current = active;
  const notified = useRef("");
  const reload = query.reload;
  const notify = useCallback(
    (state: FrozenThreadState) => {
      if (notified.current !== state) {
        notified.current = state;
        onFrozen(state);
      }
    },
    [onFrozen],
  );
  useEffect(() => {
    // 抽屉保留草稿时不轮询，也不丢弃已接受的清理。恢复后再读取服务端进度。
    if (active && refreshPending.current) {
      refreshPending.current = false;
      attempts.current = 0;
      reload();
      return;
    }
    if (!query.data || query.data.state === "ACTIVE") return;
    notify(query.data.state);
    if (
      !active ||
      query.loading ||
      query.error ||
      query.data.state !== "PURGING" ||
      attempts.current >= ThreadPurgeLimits.maxPollAttempts
    )
      return;
    const timer = setTimeout(() => {
      if (!visible.current) return;
      attempts.current += 1;
      reload();
    }, ThreadPurgeLimits.pollIntervalMs);
    return () => clearTimeout(timer);
  }, [active, query.data, query.loading, query.error, reload, notify]);
  const refresh = () => {
    attempts.current = 0;
    reload();
  };
  const submit = (reason: string) =>
    mutation.run(async () => {
      const result = await api.request(
        `/agent-threads/${threadId}/purge`,
        purgeSchema,
        {
          method: "POST",
          body: { confirmed: true, reason } satisfies PurgeThreadRequest,
        },
      );
      if (result.state !== "ACTIVE") notify(result.state);
      if (visible.current) refresh();
      else refreshPending.current = true;
    }, "清理请求已接受；请以下方服务端进度为准。");
  return {
    query,
    mutation,
    refresh,
    submit,
    pollExhausted: attempts.current >= ThreadPurgeLimits.maxPollAttempts,
  };
}
