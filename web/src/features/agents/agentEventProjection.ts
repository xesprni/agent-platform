/** 当前运行的展示投影：正文独立累计，原始事件仍有界且不伪造合并事件。 */
import { AgentDefaults, type AgentEvent } from "./types";

export interface AgentReplyProjection {
  runId: string;
  content: string;
  completed: boolean;
  truncated: boolean;
}

export interface AgentEventSnapshot {
  events: AgentEvent[];
  reply: AgentReplyProjection;
}

/** 一个订阅生命周期拥有一个实例；重连复用，换运行或显式刷新重新回放。 */
export class AgentEventProjection {
  private sequence = 0;
  private value: AgentEventSnapshot;
  cursor = "";

  constructor(private readonly runId: string) {
    this.value = {
      events: [],
      reply: { runId, content: "", completed: false, truncated: false },
    };
  }

  get snapshot(): AgentEventSnapshot {
    return this.value;
  }

  accept(event: AgentEvent): boolean {
    if (!event.id.startsWith(`${this.runId}:`)) return false;
    // 合成终态共享最后持久序号，必须独立接纳；它不推进重连游标。
    const syntheticStatus =
      event.type === "run.status" &&
      event.id ===
        `${this.runId}:${event.sequence}:status:${String(event.payload.status)}`;
    if (!syntheticStatus && event.sequence <= this.sequence) return false;
    if (!syntheticStatus) {
      this.sequence = event.sequence;
      this.cursor = event.id;
    }
    const events = this.value.events.filter((item) => item.id !== event.id);
    this.value = {
      events: [...events, event].slice(-AgentDefaults.maxEvents),
      reply: this.projectReply(event),
    };
    return true;
  }

  private projectReply(event: AgentEvent): AgentReplyProjection {
    const previous = this.value.reply;
    const content = event.payload.content;
    if (typeof content !== "string") return previous;
    if (event.type === "message.completed") {
      // 工具运行可能只有过程文字。空最终帧不能擦掉已收到的公开增量。
      return content.trim() ? this.limit(content, true) : previous;
    }
    if (
      event.type !== "message.delta" ||
      previous.completed ||
      previous.truncated
    )
      return previous;
    // 只拼接剩余容量，避免单个过大片段使临时字符串突破预览预算。
    const remaining =
      AgentDefaults.maxReplyCharacters - previous.content.length;
    return this.limit(
      previous.content + content.slice(0, remaining),
      false,
      content.length > remaining,
    );
  }

  private limit(
    content: string,
    completed: boolean,
    overflow = false,
  ): AgentReplyProjection {
    let preview = content.slice(0, AgentDefaults.maxReplyCharacters);
    const truncated = overflow || preview.length < content.length;
    if (truncated && /[\uD800-\uDBFF]$/.test(preview))
      preview = preview.slice(0, -1);
    return {
      runId: this.runId,
      content: preview,
      completed,
      truncated,
    };
  }
}
