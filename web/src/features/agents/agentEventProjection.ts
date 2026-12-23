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
  callChainEvents: AgentEvent[];
  reply: AgentReplyProjection;
}

/** 一个订阅生命周期拥有一个实例；重连复用，换运行或显式刷新重新回放。 */
export class AgentEventProjection {
  private sequence = 0;
  private readonly events = new EventWindow();
  private readonly chain = new EventWindow();
  private reply: AgentReplyProjection;
  cursor = "";

  constructor(private readonly runId: string) {
    this.reply = { runId, content: "", completed: false, truncated: false };
  }

  get currentReply(): AgentReplyProjection {
    return this.reply;
  }

  get snapshot(): AgentEventSnapshot {
    return {
      events: this.events.snapshot,
      callChainEvents: this.chain.snapshot,
      reply: this.reply,
    };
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
    this.events.append(event);
    if (event.type !== "message.delta") this.chain.append(event);
    this.reply = this.projectReply(event);
    return true;
  }

  private projectReply(event: AgentEvent): AgentReplyProjection {
    const previous = this.reply;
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

/** Map 按插入顺序淘汰；只在提交时复制变动的窗口，已交给 React 的数组保持不变。 */
class EventWindow {
  private readonly items = new Map<string, AgentEvent>();
  private cached?: AgentEvent[];

  append(event: AgentEvent): void {
    this.items.delete(event.id);
    this.items.set(event.id, event);
    if (this.items.size > AgentDefaults.maxEvents) {
      const first = this.items.keys().next();
      if (!first.done) this.items.delete(first.value);
    }
    this.cached = undefined;
  }

  get snapshot(): AgentEvent[] {
    return (this.cached ??= Array.from(this.items.values()));
  }
}

/** 每次订阅独享正文通道。只有正文组件订阅时才省掉父级的连续增量更新。 */
export class AgentReplySource {
  private current?: AgentReplyProjection;
  private receiving = false;
  readonly isReceiving = () => this.receiving;
  private readonly listeners = new Set<() => void>();
  readonly read = () => this.current;
  readonly subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  publish(reply: AgentReplyProjection, receiving: boolean): boolean {
    this.receiving = receiving;
    this.current = reply;
    for (const notify of this.listeners) notify();
    return this.listeners.size > 0;
  }
}
