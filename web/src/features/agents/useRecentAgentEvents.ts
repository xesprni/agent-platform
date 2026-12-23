/** 仅保留当前会话最近一次已观察运行的展示事件，不延长运行占用或建立额外 SSE。 */
import { useEffect, useMemo, useRef, useState } from "react";
import { AgentDefaults, type AgentEvent } from "./types";
import type { AgentReplyProjection } from "./agentEventProjection";

interface RecentAgentEventsOptions {
  /** 包含可信身份、会话和可见权限；切换后不能复用上一上下文的展示缓存。 */
  identityKey: string;
  /** 活动运行或服务端确认的最近运行；单一SSE负责读取持久历史事件。 */
  runId: string;
  events: readonly AgentEvent[];
  callChainEvents?: readonly AgentEvent[];
  reply?: AgentReplyProjection;
  enabled: boolean;
}

interface RecentAgentEvents {
  identityKey: string;
  runId: string;
  events: readonly AgentEvent[];
  callChainEvents?: readonly AgentEvent[];
  reply?: AgentReplyProjection;
}

interface EventSourceIdentity {
  identityKey: string;
  runId: string;
  isolated: boolean;
}

/**
 * 终态释放 active_run_id 后保留最后一条链；单一缓存沿用 SSE 的500事件上限。
 * 事件ID由服务端编码为 runId:sequence，首帧旧流不能归入新运行。该投影不参与发送、
 * 取消、恢复或权限判定；冻结、身份、线程或运行变化立即隐藏旧值并清理缓存。
 */
export function useRecentAgentEvents({
  identityKey,
  runId,
  events,
  callChainEvents,
  reply,
  enabled,
}: RecentAgentEventsOptions) {
  const recent = useRef<RecentAgentEvents | null>(null);
  const [source, setSource] = useState<EventSourceIdentity>({
    identityKey,
    runId,
    isolated: !enabled,
  });
  // 传输Hook只声明Run身份，无法证明同Run非空数组属于变化后的权限世代。
  // 因此保守隔离该Run直到真实新Run，不为展示缓存重连或修改权威运行控制。
  const isolated =
    !enabled ||
    (source.runId === runId &&
      (source.isolated || source.identityKey !== identityKey));
  useEffect(() => {
    setSource((previous) =>
      previous.identityKey === identityKey &&
      previous.runId === runId &&
      previous.isolated === isolated
        ? previous
        : { identityKey, runId, isolated },
    );
  }, [identityKey, runId, isolated]);
  const visible = enabled && !isolated;
  const ownedReply =
    visible && runId && reply?.runId === runId ? reply : undefined;
  const ownedEvents = useMemo(
    () =>
      visible && runId
        ? events
            .filter((event) => event.id.startsWith(`${runId}:`))
            .slice(-AgentDefaults.maxEvents)
        : [],
    [visible, runId, events],
  );
  const ownedChain = useMemo(
    () =>
      visible && runId && callChainEvents
        ? callChainEvents
            .filter((event) => event.id.startsWith(runId + ":"))
            .slice(-AgentDefaults.maxEvents)
        : undefined,
    [visible, runId, callChainEvents],
  );
  useEffect(() => {
    if (
      !visible ||
      !runId ||
      recent.current?.identityKey !== identityKey ||
      recent.current.runId !== runId
    )
      recent.current = null;
    if (ownedEvents.length)
      recent.current = {
        identityKey,
        runId,
        events: ownedEvents,
        reply: ownedReply,
        callChainEvents: ownedChain,
      };
  }, [visible, identityKey, runId, ownedEvents, ownedReply, ownedChain]);
  if (
    ownedEvents.length === 0 &&
    visible &&
    recent.current?.identityKey === identityKey &&
    recent.current.runId === runId
  )
    return recent.current;
  return {
    runId: visible ? runId : "",
    events: ownedEvents,
    callChainEvents: ownedChain,
    reply: ownedReply,
  };
}
