/** 按持久消息的顺序呈现对话，每轮的过程正文和执行记录紧随该轮。 */
import { memo, Fragment, useMemo } from "react";
import { AgentChatMessage } from "./AgentChatMessage";
import { AgentTurnRecord } from "./AgentTurnRecord";
import type { ConversationMessage, ReplyPreviews } from "./agentMessagePage";

interface TranscriptProps {
  messages: readonly ConversationMessage[];
  replyPreviews: ReplyPreviews;
  displayRunId: string;
  correctionById: ReadonlyMap<string, string>;
}

interface ConversationTurn {
  runId: string;
  messages: ConversationMessage[];
  hasFinalReply: boolean;
}

function groupTurns(
  messages: readonly ConversationMessage[],
): ConversationTurn[] {
  const turns = new Map<string, ConversationTurn>();
  for (const message of messages) {
    let turn = turns.get(message.run_id);
    if (!turn) {
      turn = { runId: message.run_id, messages: [], hasFinalReply: false };
      turns.set(message.run_id, turn);
    }
    if (message.role === "assistant") {
      if (!message.content.trim()) continue;
      turn.hasFinalReply = true;
    }
    turn.messages.push(message);
  }
  return Array.from(turns.values());
}

/** 同一轮可能包含多次用户纠正。保留所有非空消息，空助手行不占一个气泡。 */
export const AgentConversationTranscript = memo(
  function AgentConversationTranscript({
    messages,
    replyPreviews,
    displayRunId,
    correctionById,
  }: TranscriptProps) {
    const turns = useMemo(() => groupTurns(messages), [messages]);
    return turns.map(({ runId, messages: items, hasFinalReply }) => {
      const historical = runId !== displayRunId;
      const preview =
        historical && !hasFinalReply ? replyPreviews[runId] : undefined;
      return (
        <Fragment key={runId}>
          {items.map((message) => (
            <AgentChatMessage
              key={message.id}
              messageId={message.id}
              role={message.role}
              content={message.content}
              correctionNote={correctionById.get(message.id)}
            />
          ))}
          {preview?.content && (
            <AgentChatMessage
              role="assistant"
              content={preview.content}
              processOutput
              truncated={preview.truncated}
            />
          )}
          {preview?.truncated && <AgentTurnRecord runId={runId} kind="reply" />}
          {historical && (
            <AgentTurnRecord runId={runId} includeReply={hasFinalReply} />
          )}
        </Fragment>
      );
    });
  },
);
