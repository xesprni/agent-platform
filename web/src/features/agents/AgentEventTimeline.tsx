/** 流式正文连续阅读；执行过程只展示语义摘要，原事件按需查阅。 */
import { memo, useMemo, useSyncExternalStore } from "react";
import { Feedback } from "../../components/ui";
import { AgentChatMessage } from "./AgentChatMessage";
import { AgentCallChain } from "./AgentCallChain";
import { AgentTurnRecord } from "./AgentTurnRecord";
import type { ReplyPreview } from "./agentMessagePage";
import { projectCallChain, type CallChainProjection } from "./callChain";
import type { AgentEvent, AgentMessage } from "./types";
import type {
  AgentReplyProjection,
  AgentReplySource,
} from "./agentEventProjection";

class ReplyDisplayState {
  static readonly active = new Set(["RUNNING", "QUEUED"]);
  static readonly stopped = new Set([
    "SUCCEEDED",
    "FAILED",
    "CANCELLED",
    "TIMED_OUT",
    "INTERRUPTED",
    "WAITING_APPROVAL",
    "RECOVERY_PENDING",
  ]);
}

interface TimelineProps {
  events: readonly AgentEvent[];
  runId: string;
  runStatus?: string;
  reply?: AgentReplyProjection;
  source?: AgentReplySource;
  preview?: ReplyPreview;
  persistedReplies: readonly Pick<AgentMessage, "run_id" | "content">[];
}

export const AgentEventTimeline = memo(function AgentEventTimeline(
  props: TimelineProps,
) {
  const { events, runStatus, runId, source } = props;
  const chain = useMemo(
    () => projectCallChain(events, runStatus),
    [events, runStatus],
  );
  return (
    <>
      <ChainStatus key={runId} source={source} chain={chain} />
      <AgentStreamReply {...props} />
    </>
  );
});

/** 只在进入或离开接收阶段切换摘要，逐字增量不重跑调用链投影。 */
function ChainStatus({
  source,
  chain,
}: {
  source?: AgentReplySource;
  chain: CallChainProjection;
}) {
  const receiving = useSyncExternalStore(
    source?.subscribe ?? subscribeNone,
    source?.isReceiving ?? (() => false),
  );
  const display =
    receiving && !chain.stopped
      ? {
          ...chain,
          current: { label: "正在接收回复", state: "running" as const },
        }
      : chain;
  return <AgentCallChain chain={display} />;
}

function subscribeNone() {
  return () => undefined;
}

/** 只有正文订阅每批增量，调用链、历史记录和输入框不随 token 重绘。 */
function AgentStreamReply({
  events,
  runStatus,
  runId,
  source,
  reply,
  preview,
  persistedReplies,
}: TimelineProps) {
  const live = useSyncExternalStore(
    source?.subscribe ?? subscribeNone,
    source?.read ?? (() => reply),
  );
  const currentReply = live?.content ? live : reply;
  const { completedContent, lastStatus } = useMemo(
    () => replyFacts(events),
    [events],
  );
  const knownRunStatus =
    runStatus &&
    (ReplyDisplayState.stopped.has(runStatus) ||
      ReplyDisplayState.active.has(runStatus))
      ? runStatus
      : lastStatus;
  const stopped = ReplyDisplayState.stopped.has(knownRunStatus ?? "");
  const ownedReply = currentReply?.runId === runId ? currentReply : undefined;
  const replyCompleted = ownedReply?.completed ?? Boolean(completedContent);
  const streamed =
    ownedReply?.content ??
    completedContent ??
    events
      .filter(
        (event) =>
          event.type === "message.delta" &&
          typeof event.payload.content === "string",
      )
      .map((event) => event.payload.content)
      .join("");
  // 首次回放可能只到半句，消息页携带的同轮过程预览可先展示。较长的实时正文仍保留。
  const usePreview = Boolean(
    preview && !replyCompleted && preview.content.length >= streamed.length,
  );
  const content = usePreview && preview ? preview.content : streamed;
  // 回放尚未读到终态时，超过服务端预览长度的增量也可能只覆盖本轮的一部分。
  const truncated = usePreview
    ? preview?.truncated
    : ownedReply?.truncated ||
      (!replyCompleted &&
        preview?.truncated &&
        !ReplyDisplayState.stopped.has(lastStatus ?? ""));
  const processOutput =
    !replyCompleted && (Boolean(preview) || knownRunStatus === "SUCCEEDED");
  // 单次运行的最终回复与completed事件同事务保存，重连回放delta不再复制持久消息。
  // 旧投影没有run_id时只对completed全文保守去重，不吞掉与历史回复同文的新增量。
  const hasPersistedReply =
    (Boolean(runId) &&
      persistedReplies.some(
        (reply) => reply.run_id === runId && reply.content.trim(),
      )) ||
    (replyCompleted &&
      !ownedReply?.truncated &&
      persistedReplies.some(
        (reply) => reply.run_id == null && reply.content === content,
      ));
  return (
    <>
      {truncated && !hasPersistedReply && (
        <Feedback
          placement="inline"
          error="回复较长，当前预览仅显示前面的内容。"
        />
      )}
      {content.trim() && !hasPersistedReply && (
        <AgentChatMessage
          role="assistant"
          content={content}
          pending={!replyCompleted && !stopped && !processOutput}
          incomplete={!replyCompleted && stopped && !processOutput}
          processOutput={processOutput}
          truncated={truncated}
        />
      )}
      {processOutput && truncated && !hasPersistedReply && (
        <AgentTurnRecord runId={runId} kind="reply" />
      )}
    </>
  );
}

function replyFacts(events: readonly AgentEvent[]) {
  let completedContent: string | undefined;
  for (let index = events.length - 1; index >= 0; index -= 1) {
    const value = events[index].payload.content;
    if (
      events[index].type === "message.completed" &&
      typeof value === "string" &&
      value.trim()
    ) {
      completedContent = value;
      break;
    }
  }
  // 失败/等待后的尾部增量不是完整答复，也不应继续展示为生成中。
  const lastStatus = events
    .filter((event) => event.type === "run.status")
    .map((event) => String(event.payload.status))
    .filter(
      (status) =>
        ReplyDisplayState.stopped.has(status) ||
        ReplyDisplayState.active.has(status),
    )
    .at(-1);
  return { completedContent, lastStatus };
}
