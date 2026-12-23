/**
 * 将有界 SSE 事件线性投影为展示步骤，不请求数据或改变运行状态。
 * 模型仅按 call_index、工具仅按 tool_call_id 配对；摘要不推断工具业务结果。
 * 原始事件保留供按需核验，缺失/倒置时间不会生成估算耗时。
 */
import type { AgentEvent } from "./types";
import { compactionEventView } from "./contextCompaction";

export type CallChainState =
  | "running"
  | "returned"
  | "failed"
  | "waiting"
  | "recorded"
  | "finished"
  | "unknown";

export interface CallChainStep {
  id: string;
  kind:
    | "model"
    | "context"
    | "tool"
    | "retry"
    | "run"
    | "approval"
    | "message"
    | "unknown";
  label: string;
  state: CallChainState;
  detail: string;
  startedAt?: string;
  endedAt?: string;
  durationSeconds?: number;
  observedAt?: string;
  events: AgentEvent[];
}

export interface CallChainProjection {
  stopped?: boolean;
  steps: readonly CallChainStep[];
  rawEvents: readonly AgentEvent[];
  current:
    | {
        label: string;
        state: CallChainState;
        context?: {
          detail: string;
          elapsedSeconds?: number;
          observedAt?: string;
          startedAt?: string;
        };
      }
    | undefined;
}

/** 展示长度有界；完整名称、错误码和载荷仍可从原始事件读取。 */
class CallChainDisplay {
  static readonly maxSummaryCharacters = 96;
  static readonly millisecondsPerSecond = 1000;
  static readonly runStates: ReadonlyMap<
    string,
    { label: string; state: CallChainState }
  > = new Map([
    ["QUEUED", { label: "运行排队中", state: "waiting" }],
    ["RUNNING", { label: "运行已开始", state: "recorded" }],
    ["WAITING_APPROVAL", { label: "等待人工确认", state: "waiting" }],
    ["RECOVERY_PENDING", { label: "等待恢复处理", state: "waiting" }],
    ["INTERRUPTED", { label: "运行已中断", state: "unknown" }],
    ["SUCCEEDED", { label: "运行已完成", state: "finished" }],
    ["FAILED", { label: "运行失败", state: "failed" }],
    ["CANCELLED", { label: "运行已取消", state: "recorded" }],
    ["TIMED_OUT", { label: "运行已超时", state: "failed" }],
  ]);
  static readonly stoppedRunStates: ReadonlySet<string> = new Set([
    "WAITING_APPROVAL",
    "RECOVERY_PENDING",
    "INTERRUPTED",
    "SUCCEEDED",
    "FAILED",
    "CANCELLED",
    "TIMED_OUT",
  ]);
}

function shortText(value: unknown): string {
  if (typeof value !== "string") return "";
  return value.length > CallChainDisplay.maxSummaryCharacters
    ? `${value.slice(0, CallChainDisplay.maxSummaryCharacters)}…`
    : value;
}

function nonNegativeNumber(value: unknown): number | undefined {
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? value
    : undefined;
}

function requestIndex(value: unknown): number | undefined {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0
    ? value
    : undefined;
}

function validTime(value: unknown): string | undefined {
  return typeof value === "string" && Number.isFinite(Date.parse(value))
    ? value
    : undefined;
}

function elapsedSeconds(
  start: AgentEvent,
  end: AgentEvent,
): number | undefined {
  const startedAt = validTime(start.created_at);
  const endedAt = validTime(end.created_at);
  if (!startedAt || !endedAt || end.sequence <= start.sequence)
    return undefined;
  const milliseconds = Date.parse(endedAt) - Date.parse(startedAt);
  return milliseconds >= 0
    ? milliseconds / CallChainDisplay.millisecondsPerSecond
    : undefined;
}

function baseStep(
  event: AgentEvent,
  definition: Pick<CallChainStep, "kind" | "label" | "state">,
): CallChainStep {
  return {
    id: event.id,
    ...definition,
    detail: "",
    startedAt: validTime(event.created_at),
    events: [event],
  };
}

function modelState(eventType: string): CallChainState {
  if (eventType === "model.attempt.started") return "running";
  if (eventType === "model.attempt.failed") return "failed";
  return "returned";
}

function modelLabel(event: AgentEvent): string {
  if (event.payload.purpose === "context_summary") return "整理上下文";
  const index = requestIndex(event.payload.call_index);
  return index === undefined
    ? "模型请求（序号未记录）"
    : `第${index}次模型请求`;
}

function toolLabel(event: AgentEvent): string {
  const name = shortText(event.payload.name);
  return name ? `工具 ${name}` : "工具调用（名称未记录）";
}

/** 只有真实开始早于结束才配对；重名工具、无身份和倒序片段保持独立。 */
function finishStep(step: CallChainStep, event: AgentEvent): void {
  const start = step.events[0];
  step.events.push(event);
  step.endedAt = validTime(event.created_at);
  step.durationSeconds =
    event.type === "model.attempt.completed"
      ? (nonNegativeNumber(event.payload.elapsed_seconds) ??
        elapsedSeconds(start, event))
      : elapsedSeconds(start, event);
  step.state = event.type === "model.attempt.failed" ? "failed" : "returned";
  if (step.state === "failed") {
    const code = shortText(event.payload.error_code);
    step.detail = code ? `错误码：${code}` : "未记录错误码";
  }
}

/** 终态/人工等待只停止进度展示；缺失返回事件不等同工具失败或已回滚。 */
function closePending(steps: Iterable<CallChainStep>): void {
  for (const step of steps) {
    if (
      (step.kind === "model" ||
        step.kind === "tool" ||
        step.kind === "context") &&
      step.state === "running"
    ) {
      step.state = "unknown";
      step.detail =
        step.kind === "context"
          ? [step.detail, "整理已停止，完成状态未确认"]
              .filter(Boolean)
              .join("；")
          : "未记录完成事件，结果未知";
    }
  }
}

/** 一次遍历配对调用，每个待完成步骤最多收尾一次；空间与输入事件数线性相关。 */
export function projectCallChain(
  events: readonly AgentEvent[],
  runStatus?: string,
): CallChainProjection {
  const steps: CallChainStep[] = [];
  const rawEvents: AgentEvent[] = [];
  const openModels = new Map<number, CallChainStep>();
  const openTools = new Map<string, CallChainStep>();
  const pending = new Set<CallChainStep>();
  const openCompactions = new Map<string, CallChainStep>();
  const summaryOwners = new Map<number, CallChainStep>();
  let activeCompaction: CallChainStep | undefined;
  let current: CallChainProjection["current"];
  let stopped = false;

  for (const event of events) {
    if (event.type === "message.delta") {
      if (!stopped) current = { label: "正在接收回复", state: "running" };
      continue;
    }
    rawEvents.push(event);
    // 摘要日志用于恢复和幂等，普通调用链不渲染其正文或把持久化记作执行阶段。
    if (
      event.type === "context.compaction.requested" ||
      event.type === "context.compaction.summary.saved"
    )
      continue;
    // 用户纠正是消息事实，不是模型/工具执行步骤，不能覆盖正在执行或终态摘要。
    if (
      event.type === "message.steering.queued" ||
      event.type === "message.steering.applied"
    ) {
      const applied = event.type === "message.steering.applied";
      steps.push(
        baseStep(event, {
          kind: "message",
          label: applied ? "纠正已加入上下文" : "纠正待加入上下文",
          state: "recorded",
        }),
      );
      continue;
    }
    let step: CallChainStep;
    let recognizedRunStatus = false;
    const compaction = compactionEventView(event);
    const modelIndex = requestIndex(event.payload.call_index);
    const summaryOwner =
      modelIndex === undefined ? undefined : summaryOwners.get(modelIndex);
    if (
      !compaction &&
      activeCompaction &&
      (event.payload.purpose === "context_summary" ||
        summaryOwner === activeCompaction ||
        event.type === "model.retry")
    ) {
      // 摘要请求归入当前整理周期；逐次模型请求仍保留在原始证据，不能冲掉阶段进度。
      activeCompaction.events.push(event);
      if (modelIndex !== undefined) {
        if (event.type === "model.attempt.started")
          summaryOwners.set(modelIndex, activeCompaction);
        else summaryOwners.delete(modelIndex);
      }
      continue;
    }
    if (event.type === "context.compacted") {
      const previous = steps.at(-1);
      if (
        previous?.kind === "context" &&
        previous.events.some((item) => compactionEventView(item))
      ) {
        previous.events.push(event);
        continue;
      }
    }
    if (compaction) {
      // 恢复时同一指纹可再次started；旧周期没有完成证据时保持未确认。
      if (compaction.kind === "started" && activeCompaction) {
        closePending([activeCompaction]);
        pending.delete(activeCompaction);
        openCompactions.clear();
        summaryOwners.clear();
      }
      const existing =
        compaction.kind !== "started" && compaction.identifier
          ? openCompactions.get(compaction.identifier)
          : undefined;
      const finished =
        compaction.kind === "completed" || compaction.kind === "failed";
      if (existing) {
        step = existing;
        step.events.push(event);
      } else {
        step = baseStep(event, {
          kind: "context",
          label: compaction.label,
          state: "running",
        });
        if (compaction.kind !== "started") step.startedAt = undefined;
        steps.push(step);
      }
      step.label = compaction.label;
      step.detail = compaction.detail || step.detail;
      step.durationSeconds = compaction.elapsedSeconds ?? step.durationSeconds;
      step.observedAt = validTime(event.created_at);
      step.state =
        compaction.kind === "failed"
          ? "failed"
          : finished
            ? "finished"
            : "running";
      if (finished) {
        step.endedAt = validTime(event.created_at);
        pending.delete(step);
        if (compaction.identifier)
          openCompactions.delete(compaction.identifier);
        if (activeCompaction === step) activeCompaction = undefined;
      } else {
        pending.add(step);
        activeCompaction = step;
        if (compaction.identifier)
          openCompactions.set(compaction.identifier, step);
      }
    } else if (event.type === "context.compacted") {
      step = baseStep(event, {
        kind: "context",
        label: "上下文整理完成",
        state: "finished",
      });
      steps.push(step);
    } else if (
      [
        "model.attempt.started",
        "model.attempt.completed",
        "model.attempt.failed",
      ].includes(event.type)
    ) {
      const index = requestIndex(event.payload.call_index);
      const open = index === undefined ? undefined : openModels.get(index);
      if (
        event.type !== "model.attempt.started" &&
        open &&
        event.sequence > open.events[0].sequence
      ) {
        finishStep(open, event);
        pending.delete(open);
        if (index !== undefined) openModels.delete(index);
        step = open;
      } else {
        step = baseStep(event, {
          kind:
            event.payload.purpose === "context_summary" ? "context" : "model",
          label: modelLabel(event),
          state: modelState(event.type),
        });
        const retryIndex = nonNegativeNumber(event.payload.retry_index);
        if (
          retryIndex !== undefined &&
          Number.isSafeInteger(retryIndex) &&
          retryIndex > 0
        )
          step.detail = `第${retryIndex}次重试`;
        if (event.type === "model.attempt.failed")
          step.detail = shortText(event.payload.error_code);
        if (event.type === "model.attempt.completed")
          step.durationSeconds = nonNegativeNumber(
            event.payload.elapsed_seconds,
          );
        steps.push(step);
        if (event.type === "model.attempt.started") {
          pending.add(step);
          if (index !== undefined) openModels.set(index, step);
        }
      }
    } else if (
      event.type === "tool.started" ||
      event.type === "tool.completed"
    ) {
      const identifier =
        typeof event.payload.tool_call_id === "string" &&
        event.payload.tool_call_id
          ? event.payload.tool_call_id
          : undefined;
      const open =
        identifier === undefined ? undefined : openTools.get(identifier);
      if (
        event.type === "tool.completed" &&
        open &&
        event.sequence > open.events[0].sequence
      ) {
        finishStep(open, event);
        pending.delete(open);
        if (identifier !== undefined) openTools.delete(identifier);
        step = open;
      } else {
        step = baseStep(event, {
          kind: "tool",
          label: toolLabel(event),
          state: event.type === "tool.started" ? "running" : "returned",
        });
        steps.push(step);
        if (event.type === "tool.started") {
          pending.add(step);
          if (identifier !== undefined) openTools.set(identifier, step);
        }
      }
    } else if (event.type === "model.retry") {
      const index = requestIndex(event.payload.retry_index);
      step = baseStep(event, {
        kind: "retry",
        label:
          index !== undefined ? `准备第${index}次模型重试` : "准备重试模型",
        state: "recorded",
      });
      step.detail = shortText(event.payload.error_code);
      steps.push(step);
    } else if (event.type === "run.status") {
      const status =
        typeof event.payload.status === "string" ? event.payload.status : "";
      const definition = CallChainDisplay.runStates.get(status);
      recognizedRunStatus = Boolean(definition);
      step = baseStep(event, {
        kind: "run",
        label: definition?.label ?? "运行状态未识别",
        state: definition?.state ?? "unknown",
      });
      if (!definition) step.detail = shortText(status);
      // 未识别的新状态不证明执行已恢复；只有已知运行状态能改变停止边界。
      if (definition) stopped = CallChainDisplay.stoppedRunStates.has(status);
      steps.push(step);
    } else if (event.type === "approval.required") {
      step = baseStep(event, {
        kind: "approval",
        label: "等待人工确认",
        state: "waiting",
      });
      stopped = true;
      steps.push(step);
    } else if (event.type === "message.completed") {
      step = baseStep(event, {
        kind: "message",
        label: "回复已记录",
        state: "recorded",
      });
      steps.push(step);
    } else if (event.type === "run.recovery") {
      step = baseStep(event, {
        kind: "run",
        label: "运行恢复记录",
        state: "recorded",
      });
      steps.push(step);
    } else {
      step = baseStep(event, {
        kind: "unknown",
        label: "其它执行事件",
        state: "unknown",
      });
      step.detail = shortText(event.type);
      steps.push(step);
    }
    if (stopped) {
      // 每个未结束步骤最多收尾一次；恢复后的同名/同序号事件不能跨等待边界猜配对。
      closePending(pending);
      pending.clear();
      openModels.clear();
      openTools.clear();
      openCompactions.clear();
      summaryOwners.clear();
      activeCompaction = undefined;
    }
    // 未知扩展事件保留证据，但不能覆盖已收到的权威终态/人工等待摘要。
    if (!stopped || recognizedRunStatus || event.type === "approval.required") {
      current = {
        label: step.label,
        state: step.state,
        ...(step.kind === "context"
          ? {
              context: {
                detail: step.detail,
                elapsedSeconds: step.durationSeconds,
                observedAt: step.observedAt,
                startedAt: step.startedAt,
              },
            }
          : {}),
      };
    }
  }
  // REST终态可能先于可读取的最终SSE事件到达，不能因此继续显示整理动画。
  if (runStatus && CallChainDisplay.stoppedRunStates.has(runStatus)) {
    closePending(pending);
    current = CallChainDisplay.runStates.get(runStatus);
  }
  return {
    steps,
    rawEvents,
    current,
    stopped: stopped || CallChainDisplay.stoppedRunStates.has(runStatus ?? ""),
  };
}
