/** 上下文整理只投影阶段及有界请求额度；原始提示词、摘要正文与token细节不进入普通进度。 */
import type { AgentEvent } from "./types";

class CompactionDisplay {
  static readonly eventKinds: ReadonlyMap<string, CompactionEventKind> =
    new Map([
      ["context.compaction.started", "started"],
      ["context.compaction.progress", "progress"],
      ["context.compaction.completed", "completed"],
      ["context.compaction.failed", "failed"],
    ]);
  static readonly phases: ReadonlyMap<string, string> = new Map([
    ["preparing", "整理历史上下文"],
    ["summarizing", "生成上下文摘要"],
    ["reused", "使用已整理的上下文"],
    ["completed", "上下文整理完成"],
  ]);
}
export type CompactionEventKind =
  | "started"
  | "progress"
  | "completed"
  | "failed";
export interface CompactionEventView {
  kind: CompactionEventKind;
  identifier?: string;
  label: string;
  detail: string;
  elapsedSeconds?: number;
}
function safeCount(value: unknown): number | undefined {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0
    ? value
    : undefined;
}

/** completed_requests是累计预留额度，不能呈现为已完成工作量或虚构百分比。 */
export function compactionEventView(
  event: AgentEvent,
): CompactionEventView | undefined {
  const kind = CompactionDisplay.eventKinds.get(event.type);
  if (!kind) return undefined;
  const used = safeCount(event.payload.completed_requests);
  const maximum = safeCount(event.payload.max_requests);
  const detail =
    used !== undefined &&
    maximum !== undefined &&
    maximum > 0 &&
    used <= maximum
      ? `摘要请求 ${used} 次，最多 ${maximum} 次`
      : "";
  const phase =
    typeof event.payload.phase === "string" ? event.payload.phase : "";
  const elapsed = event.payload.elapsed_seconds;
  return {
    kind,
    identifier:
      typeof event.payload.compaction_id === "string" &&
      event.payload.compaction_id
        ? event.payload.compaction_id
        : undefined,
    label:
      kind === "failed"
        ? "上下文整理未完成"
        : kind === "completed"
          ? event.payload.reused === true
            ? "已复用上下文整理结果"
            : "上下文整理完成"
          : (CompactionDisplay.phases.get(phase) ?? "整理上下文"),
    detail,
    elapsedSeconds:
      typeof elapsed === "number" &&
      Number.isFinite(elapsed) &&
      elapsed >= 0 &&
      elapsed <= Number.MAX_SAFE_INTEGER
        ? elapsed
        : undefined,
  };
}
