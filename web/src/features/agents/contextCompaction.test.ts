/** 整理周期与物理摘要请求分层，恢复及终态均以持久事件/权威运行状态为准。 */
import { describe, expect, it } from "vitest";
import { projectCallChain } from "./callChain";
import { compactionEventView } from "./contextCompaction";
import type { AgentEvent } from "./types";

const event = (
  sequence: number,
  type: string,
  payload: AgentEvent["payload"] = {},
): AgentEvent => ({
  id: String(sequence),
  sequence,
  type,
  payload,
  created_at: `2026-10-30T00:00:${String(sequence).padStart(2, "0")}Z`,
});
const progress = {
  compaction_id: "history-fingerprint",
  phase: "summarizing",
  completed_requests: 1,
  max_requests: 3,
  elapsed_seconds: 12,
};

describe("上下文整理进度", () => {
  it("历史摘要请求不再显示为普通模型推理，完成事件不需重复purpose", () => {
    const chain = projectCallChain([
      event(1, "model.attempt.started", {
        call_index: 53,
        purpose: "context_summary",
      }),
      event(2, "model.attempt.completed", {
        call_index: 53,
        elapsed_seconds: 15,
      }),
      event(3, "model.attempt.started", {
        call_index: 54,
        purpose: "response",
      }),
    ]);
    expect(chain.steps[0]).toMatchObject({
      kind: "context",
      label: "整理上下文",
      state: "returned",
      durationSeconds: 15,
    });
    expect(chain.steps[1].label).toBe("第54次模型请求");
  });

  it("一次整理仅显示一个周期，内部请求/重试保留明细，不覆盖真实阶段", () => {
    const events = [
      event(1, "context.compaction.started", {
        ...progress,
        phase: "preparing",
        completed_requests: 0,
      }),
      event(2, "context.compaction.progress", progress),
      event(3, "model.attempt.started", {
        call_index: 53,
        purpose: "context_summary",
      }),
      event(4, "model.attempt.failed", {
        call_index: 53,
        error_code: "MODEL_UNAVAILABLE",
      }),
      event(5, "model.retry", { retry_index: 1 }),
      event(6, "model.attempt.started", {
        call_index: 54,
        purpose: "context_summary",
      }),
      event(7, "model.attempt.completed", {
        call_index: 54,
        output: "内部摘要正文",
      }),
    ];
    const chain = projectCallChain(events);
    expect(chain.steps).toHaveLength(1);
    expect(chain.steps[0].events).toEqual(events);
    expect(chain.rawEvents).toEqual(events);
    expect(chain.current).toMatchObject({
      label: "生成上下文摘要",
      state: "running",
      context: { detail: "摘要请求 1 次，最多 3 次", elapsedSeconds: 12 },
    });
    expect(JSON.stringify(chain.current)).not.toContain("内部摘要正文");
    const completed = projectCallChain([
      ...events,
      event(8, "context.compaction.completed", {
        ...progress,
        phase: "completed",
        elapsed_seconds: 20,
      }),
      event(9, "context.compacted", {
        before_estimated_tokens: 50000,
        after_estimated_tokens: 2000,
      }),
    ]);
    expect(completed.steps).toHaveLength(1);
    expect(completed.steps[0]).toMatchObject({
      label: "上下文整理完成",
      state: "finished",
      durationSeconds: 20,
    });
  });

  it("同一指纹的恢复started开始独立周期，复用结果不伪装成新的摘要请求", () => {
    const chain = projectCallChain([
      event(1, "context.compaction.started", progress),
      event(2, "context.compaction.started", progress),
      event(3, "context.compaction.completed", { ...progress, reused: true }),
    ]);
    expect(chain.steps).toHaveLength(2);
    expect(chain.steps[0].state).toBe("unknown");
    expect(chain.steps[1]).toMatchObject({
      label: "已复用上下文整理结果",
      state: "finished",
    });
    expect(chain.steps[0].events).toHaveLength(1);
    expect(chain.steps[1].events).toHaveLength(2);
  });

  it.each(["CANCELLED", "FAILED", "SUCCEEDED", "INTERRUPTED"])(
    "缺少最终SSE事件时由REST %s终态收尾，不再持续整理",
    (status) => {
      const chain = projectCallChain(
        [event(1, "context.compaction.started", progress)],
        status,
      );
      expect(chain.current?.state).not.toBe("running");
      expect(chain.current?.context).toBeUndefined();
      expect(chain.steps[0]).toMatchObject({ state: "unknown" });
      expect(chain.steps[0].detail).toContain("整理已停止，完成状态未确认");
    },
  );

  it("失败明确显示整理未完成，截断历史也能显示有来源的进度", () => {
    const chain = projectCallChain([
      event(2, "context.compaction.progress", progress),
      event(3, "context.compaction.failed", {
        ...progress,
        error_code: "AGENT_CONTEXT_LIMIT",
      }),
    ]);
    expect(chain.steps).toHaveLength(1);
    expect(chain.steps[0].startedAt).toBeUndefined();
    expect(chain.current).toMatchObject({
      label: "上下文整理未完成",
      state: "failed",
    });
  });

  it("无效额度不伪造进度，未知事件类型不能被对象原型误识别", () => {
    for (const payload of [
      { ...progress, completed_requests: -1 },
      { ...progress, completed_requests: 4 },
      { ...progress, max_requests: 0 },
      { ...progress, completed_requests: "1" },
    ])
      expect(
        compactionEventView(event(1, "context.compaction.progress", payload))
          ?.detail,
      ).toBe("");
    expect(compactionEventView(event(1, "toString"))).toBeUndefined();
  });
});

it("恢复用摘要日志不会覆盖当前整理阶段或显示正文", () => {
  const chain = projectCallChain([
    event(1, "context.compaction.started", progress),
    event(2, "context.compaction.requested", {
      compaction_id: progress.compaction_id,
    }),
    event(3, "context.compaction.summary.saved", { summary: "内部摘要正文" }),
  ]);
  expect(chain.steps).toHaveLength(1);
  expect(chain.current).toMatchObject({
    label: "生成上下文摘要",
    state: "running",
  });
  expect(JSON.stringify(chain.current)).not.toContain("内部摘要正文");
  expect(chain.rawEvents).toHaveLength(3);
});
