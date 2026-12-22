/** 纠正请求独立于原消息提交；未知响应锁住原文与幂等键，离页只结束读取。 */
import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../../api/client";
import { useRequest } from "../../hooks/useRequest";
import type { AgentEvent } from "./types";
import {
  agentSteeringListSchema,
  agentSteeringSchema,
  AgentSteeringLabels,
  type AgentSteeringInput,
} from "./agentSteering";

interface AgentSteeringOptions {
  scopeKey: string;
  runId: string;
  canRead: boolean;
  canExecute: boolean;
  canSubmit: boolean;
  events: AgentEvent[];
  onChanged: () => void;
}
interface PendingSteering {
  scopeKey: string;
  generation: number;
  runId: string;
  input: AgentSteeringInput;
  uncertain: boolean;
}

/** 原键重新受理时服务端先查回执，只有这些明确拒绝能解除未知状态。 */
function rejected(cause: unknown, uncertain: boolean): boolean {
  return (
    cause instanceof ApiError &&
    cause.status >= 400 &&
    cause.status < 500 &&
    cause.code !== "HTTP_ERROR" &&
    cause.code !== "IDEMPOTENCY_CONFLICT" &&
    (!uncertain ||
      cause.code === "AGENT_STEERING_CLOSED" ||
      cause.code === "AGENT_STEERING_LIMIT")
  );
}

export function useAgentSteering(options: AgentSteeringOptions) {
  const { scopeKey, runId, canRead, events } = options;
  const live = useRef(options);
  live.current = options;
  const epoch = useRef({ key: scopeKey, generation: 0 });
  if (epoch.current.key !== scopeKey)
    epoch.current = { key: scopeKey, generation: epoch.current.generation + 1 };
  const mounted = useRef(true);
  const inFlight = useRef(false);
  const pendingRef = useRef<PendingSteering | null>(null);
  const [state, setState] = useState<{
    request: PendingSteering | null;
    sending: boolean;
  }>({ request: null, sending: false });
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  const query = useRequest(
    useCallback(
      async (signal: AbortSignal) => {
        if (!canRead || !runId) return null;
        const result = await api.request(
          `/agent-runs/${encodeURIComponent(runId)}/steering`,
          agentSteeringListSchema,
          { signal },
        );
        if (result.items.some((item) => item.run_id !== runId))
          throw new Error("纠正记录与当前运行不一致，请刷新核验。");
        return { scopeKey, ...result };
      },
      [canRead, runId, scopeKey],
    ),
  );
  const reload = query.reload;
  const lastRelevantEvent = events
    .filter(
      (event) =>
        event.id.startsWith(`${runId}:`) &&
        AgentSteeringLabels.acceptedEvents.has(event.type),
    )
    .at(-1);
  useEffect(() => {
    if (!lastRelevantEvent || !canRead || !runId) return;
    reload();
    live.current.onChanged();
  }, [lastRelevantEvent, reload, canRead, runId]);
  const current =
    state.request?.scopeKey === scopeKey &&
    state.request.generation === epoch.current.generation
      ? state
      : null;
  const send = async (input: AgentSteeringInput): Promise<void> => {
    if (inFlight.current) throw new Error("纠正内容正在提交，请等待。");
    const generation = epoch.current.generation;
    const assertCurrent = () => {
      if (
        !mounted.current ||
        live.current.scopeKey !== scopeKey ||
        epoch.current.generation !== generation ||
        !live.current.canExecute
      )
        throw new DOMException("对话上下文已变化", "AbortError");
    };
    assertCurrent();
    let attempt =
      pendingRef.current?.scopeKey === scopeKey &&
      pendingRef.current.generation === generation
        ? pendingRef.current
        : null;
    if (!attempt) {
      if (!options.canSubmit || !runId)
        throw new Error("当前运行已不能接收纠正，请保留内容等待下一轮。");
      attempt = {
        scopeKey,
        generation,
        runId,
        input: {
          content: input.content,
          idempotency_key: input.idempotency_key,
        },
        uncertain: false,
      };
      pendingRef.current = attempt;
    }
    const request = attempt;
    inFlight.current = true;
    setState({ request, sending: true });
    try {
      const response = await api.request(
        `/agent-runs/${encodeURIComponent(request.runId)}/steering`,
        agentSteeringSchema,
        { method: "POST", body: request.input },
      );
      if (
        response.run_id !== request.runId ||
        response.content !== request.input.content
      )
        throw new Error("纠正受理回执与原请求不一致，请核验原请求。");
      assertCurrent();
      pendingRef.current = null;
      setState({ request: null, sending: false });
      reload();
      live.current.onChanged();
    } catch (cause) {
      if (
        mounted.current &&
        live.current.scopeKey === scopeKey &&
        epoch.current.generation === generation
      ) {
        if (rejected(cause, request.uncertain)) {
          pendingRef.current = null;
          setState({ request: null, sending: false });
        } else {
          request.uncertain = true;
          setState({ request, sending: false });
        }
        reload();
        live.current.onChanged();
      }
      throw cause;
    } finally {
      inFlight.current = false;
    }
  };
  return {
    send,
    locked: Boolean(current?.request),
    retryable: Boolean(current?.request?.uncertain),
    pending: current?.sending ?? false,
    query,
    items:
      canRead && !query.loading && query.data?.scopeKey === scopeKey
        ? query.data.items
        : [],
  };
}
