/** 消息分页入口始终说明剩余方向，错误保留正文，继续读取不重发任何消息。 */
import { Button, Feedback } from "../../components/ui";
import type { ConversationMessageHistory } from "./useConversationMessages";
interface HistoryControlsProps {
  history: ConversationMessageHistory;
  onEarlier: () => void;
}
export function AgentEarlierMessages({
  history,
  onEarlier,
}: HistoryControlsProps) {
  if (!history.data?.hasEarlier && !history.earlierError) return null;
  return (
    <div className="agent-chat-history">
      <div className="agent-chat-history__actions">
        <Button
          onClick={onEarlier}
          disabled={history.loadingEarlier || history.loadingLatest}
          loading={history.loadingEarlier}
        >
          {history.earlierError ? "重试加载更早消息" : "加载更早消息"}
        </Button>
        <span className="muted">
          已加载 {history.data?.items.length ?? 0} 条，共{" "}
          {history.data?.total ?? 0} 条
        </span>
      </div>
      <Feedback error={history.earlierError} />
    </div>
  );
}
export function AgentNewerMessages({
  history,
  onLatest,
}: {
  history: ConversationMessageHistory;
  onLatest: () => void;
}) {
  if (!history.data?.hasNewer) return null;
  return (
    <div className="agent-chat-history">
      <p className="muted">还有较新的消息尚未载入。</p>
      <div className="agent-chat-history__actions">
        <Button onClick={history.reload} disabled={history.loading}>
          加载后续消息
        </Button>
        <Button onClick={onLatest} disabled={history.loading}>
          跳到最新消息
        </Button>
      </div>
    </div>
  );
}
