/** SSE 解析器支持跨分块 UTF-8、CRLF 与多行 data，不把未知事件当成执行成功。 */
import { AgentDefaults, eventSchema, type AgentEvent } from "./types";
export class EventDecoder {
  private buffer = "";
  push(text: string): AgentEvent[] {
    this.buffer += text;
    if (this.buffer.length > AgentDefaults.maxFrameBytes)
      throw new Error("事件帧超过客户端安全上限。");
    const events: AgentEvent[] = [];
    let match = /\r?\n\r?\n/.exec(this.buffer);
    while (match?.index !== undefined) {
      const frame = this.buffer.slice(0, match.index);
      this.buffer = this.buffer.slice(match.index + match[0].length);
      const data = frame
        .split(/\r?\n/)
        .filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).trimStart())
        .join("\n");
      if (data) events.push(eventSchema.parse(JSON.parse(data)));
      match = /\r?\n\r?\n/.exec(this.buffer);
    }
    return events;
  }
}
