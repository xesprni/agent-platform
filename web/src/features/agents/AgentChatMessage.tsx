/** 消息复用安全呈现和原文复制；流式回复完成前不提供整条复制。 */
import { memo, useState } from "react";
import { Bot, Copy, UserRound } from "lucide-react";
import { IconButton, MarkdownPreview, useToast } from "../../components/ui";

interface AgentChatMessageProps {
  /** 持久消息身份用于向上分页的可见位置锚点。 */
  messageId?: string;
  role: string;
  content: string;
  /** 仅表示正文仍在生成，不根据当前文本长度推断完成。 */
  pending?: boolean;
  /** 已停下但未形成完整回复，正文仍保留且可复制。 */
  incomplete?: boolean;
  /** 当前仅为有界预览，复制动作不能声称得到完整消息原文。 */
  truncated?: boolean;
  /** 来自这一轮的持久公开增量，作为过程输出展示。 */
  processOutput?: boolean;
  /** 仅表示纠正消息进入上下文的状态，不代表指令已经执行。 */
  correctionNote?: string;
}
class MessageLabels {
  static readonly roles: Readonly<Record<string, string>> = {
    user: "你",
    assistant: "助手",
    tool: "工具",
    system: "系统",
  };
  static readonly copyRoles: Readonly<Record<string, string>> = {
    user: "用户",
    assistant: "助手",
    tool: "工具",
    system: "系统",
  };
}
export const AgentChatMessage = memo(function AgentChatMessage({
  messageId,
  role,
  content,
  pending = false,
  incomplete = false,
  truncated = false,
  processOutput = false,
  correctionNote,
}: AgentChatMessageProps) {
  const appearance = role === "user" || role === "assistant" ? role : "other";
  const toast = useToast();
  const [copying, setCopying] = useState(false);
  const [failedContent, setFailedContent] = useState<string | null>(null);
  return (
    <article
      data-message-id={messageId}
      data-conversation-scroll-anchor=""
      className={`message ${appearance}${pending ? " message--streaming" : ""}`}
    >
      <div className="agent-message-heading">
        {role === "assistant" ? (
          <Bot size={14} aria-hidden="true" />
        ) : role === "user" ? (
          <UserRound size={14} aria-hidden="true" />
        ) : null}
        <strong>{MessageLabels.roles[role] ?? role}</strong>
        {processOutput && <span className="muted">过程输出</span>}
        {incomplete && <span className="muted">回复未完成</span>}
        {truncated && <span className="muted">预览已截断</span>}
        {correctionNote && (
          <span className="muted">纠正 · {correctionNote}</span>
        )}
        <IconButton
          label={
            pending
              ? "回复生成中，完成后可复制"
              : truncated
                ? "复制当前回复预览"
                : `复制${MessageLabels.copyRoles[role] ?? ""}消息原文`
          }
          variant="quiet"
          disabled={pending || copying}
          loading={copying}
          onClick={async () => {
            if (pending || copying) return;
            setCopying(true);
            try {
              // 直接复制传入正文或明确标记的预览，保留Markdown、空白和代码围栏，不读取渲染DOM。
              await navigator.clipboard.writeText(content);
              setFailedContent(null);
              toast.notify({
                message: truncated ? "当前预览已复制" : "消息原文已复制",
                key: "copy-message",
              });
            } catch {
              setFailedContent(content);
            } finally {
              setCopying(false);
            }
          }}
        >
          <Copy size={14} aria-hidden="true" />
        </IconButton>
      </div>
      {role === "assistant" ? (
        <MarkdownPreview text={content} streaming={pending} />
      ) : (
        <p>{content}</p>
      )}
      {failedContent === content && (
        <p role="alert" className="agent-message-copy-error">
          复制失败，请选中消息后手动复制，或重试复制按钮。
        </p>
      )}
    </article>
  );
});
