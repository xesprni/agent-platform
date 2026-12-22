/** 验证真实调用身份、时间证据与终态边界，不从工具返回推断业务成功。 */
import { describe, expect, it } from "vitest";
import { projectCallChain } from "./callChain";
import type { AgentEvent } from "./types";

function event(
  sequence: number,
  type: string,
  payload: AgentEvent["payload"],
  created_at?: string,
): AgentEvent {
  return { id: String(sequence), sequence, type, payload, created_at };
}

describe("调用链投影", () => {
  it("按真实模型序号区分请求、失败与重试，保留原事件", () => {
    const events = [
      event(1, "model.attempt.started", {
        call_index: 1,
        retry_index: 0,
        reserved_tokens: 4096,
      }),
      event(2, "model.attempt.failed", {
        call_index: 1,
        error_code: "MODEL_TIMEOUT",
        emitted: false,
      }),
      event(3, "model.retry", { retry_index: 1, error_code: "MODEL_TIMEOUT" }),
      event(4, "model.attempt.started", { call_index: 2, retry_index: 1 }),
      event(5, "model.attempt.completed", {
        call_index: 2,
        elapsed_seconds: 0.25,
        usage_known: true,
        reported_tokens: 10,
      }),
    ];
    const chain = projectCallChain(events);
    expect(chain.steps.map(({ label, state }) => ({ label, state }))).toEqual([
      { label: "第1次模型请求", state: "failed" },
      { label: "准备第1次模型重试", state: "recorded" },
      { label: "第2次模型请求", state: "returned" },
    ]);
    expect(chain.steps[0].detail).toContain("MODEL_TIMEOUT");
    expect(chain.steps[2].detail).toBe("第1次重试");
    expect(chain.steps[2].durationSeconds).toBe(0.25);
    expect(chain.steps[2].events.map(({ id }) => id)).toEqual(["4", "5"]);
    expect(chain.rawEvents).toEqual(events);
    expect(chain.current).toEqual({
      label: "第2次模型请求",
      state: "returned",
    });
  });

  it("同名并发工具只按tool_call_id配对，先返回的不是前一个同名调用", () => {
    const chain = projectCallChain([
      event(
        1,
        "tool.started",
        { name: "read_file", tool_call_id: "first" },
        "2026-10-27T00:00:00Z",
      ),
      event(
        2,
        "tool.started",
        { name: "read_file", tool_call_id: "second" },
        "2026-10-27T00:00:01Z",
      ),
      event(
        3,
        "tool.completed",
        { name: "read_file", tool_call_id: "second" },
        "2026-10-27T00:00:02Z",
      ),
    ]);
    expect(chain.steps).toHaveLength(2);
    expect(chain.steps[0].state).toBe("running");
    expect(chain.steps[0].durationSeconds).toBeUndefined();
    expect(chain.steps[1].state).toBe("returned");
    expect(chain.steps[1].durationSeconds).toBe(1);
    expect(chain.current?.state).toBe("returned");
    expect(chain.steps.some((step) => step.state === "finished")).toBe(false);
  });

  it("没有调用ID、开始丢失、时间缺失/非法/倒置以及倒序事件均不猜耗时", () => {
    const cases = [
      [
        event(1, "tool.started", { name: "read_file" }),
        event(2, "tool.completed", { name: "read_file" }),
      ],
      [
        event(
          1,
          "tool.completed",
          { name: "read_file", tool_call_id: "a" },
          "2026-10-27T00:00:02Z",
        ),
      ],
      [
        event(1, "tool.started", { tool_call_id: "a" }),
        event(2, "tool.completed", { tool_call_id: "a" }),
      ],
      [
        event(1, "tool.started", { tool_call_id: "a" }, "invalid"),
        event(
          2,
          "tool.completed",
          { tool_call_id: "a" },
          "2026-10-27T00:00:02Z",
        ),
      ],
      [
        event(1, "tool.started", { tool_call_id: "a" }, "2026-10-27T00:00:03Z"),
        event(
          2,
          "tool.completed",
          { tool_call_id: "a" },
          "2026-10-27T00:00:02Z",
        ),
      ],
      [
        event(2, "tool.started", { tool_call_id: "a" }, "2026-10-27T00:00:01Z"),
        event(
          1,
          "tool.completed",
          { tool_call_id: "a" },
          "2026-10-27T00:00:02Z",
        ),
      ],
    ];
    for (const events of cases)
      expect(
        projectCallChain(events).steps.every(
          (step) => step.durationSeconds === undefined,
        ),
      ).toBe(true);
    expect(projectCallChain(cases[0]).steps).toHaveLength(2);
    expect(projectCallChain(cases[5]).steps).toHaveLength(2);
  });

  it("模型完成缺少开始时仅接受服务端权威耗时，不用客户端时间估算", () => {
    expect(
      projectCallChain([
        event(1, "model.attempt.completed", {
          call_index: 4,
          elapsed_seconds: 0.5,
        }),
      ]).steps[0].durationSeconds,
    ).toBe(0.5);
    expect(
      projectCallChain([
        event(1, "model.attempt.completed", {
          call_index: 4,
          elapsed_seconds: -1,
        }),
      ]).steps[0].durationSeconds,
    ).toBeUndefined();
    const chain = projectCallChain([
      event(
        1,
        "model.attempt.started",
        { call_index: 3 },
        "2026-10-27T00:00:00Z",
      ),
      event(
        2,
        "model.attempt.completed",
        { call_index: 3 },
        "2026-10-27T00:00:02Z",
      ),
    ]);
    expect(chain.steps[0].durationSeconds).toBe(2);
  });

  it.each([
    "SUCCEEDED",
    "FAILED",
    "CANCELLED",
    "TIMED_OUT",
    "INTERRUPTED",
    "RECOVERY_PENDING",
    "WAITING_APPROVAL",
  ])("%s停止未匹配步骤的转圈并保留结果未知", (status) => {
    const chain = projectCallChain([
      event(1, "model.attempt.started", { call_index: 1 }),
      event(2, "tool.started", { name: "write_file", tool_call_id: "a" }),
      event(3, "run.status", { status }),
    ]);
    expect(chain.steps.slice(0, 2).map(({ state }) => state)).toEqual([
      "unknown",
      "unknown",
    ]);
    expect(chain.steps[1].detail).toContain("结果未知");
    expect(chain.steps[1].durationSeconds).toBeUndefined();
    expect(chain.current?.label).toBe(chain.steps[2].label);
  });

  it("人工等待默认显著，恢复后不把旧步骤重新设为进行中或跨边界配对", () => {
    const chain = projectCallChain([
      event(1, "tool.started", { name: "write_file", tool_call_id: "a" }),
      event(2, "approval.required", {
        action_requests: [{ name: "write_file" }],
      }),
      event(3, "run.status", { status: "RUNNING" }),
      event(4, "tool.completed", { name: "write_file", tool_call_id: "a" }),
    ]);
    expect(chain.steps[0].state).toBe("unknown");
    expect(chain.steps[1].state).toBe("waiting");
    expect(chain.steps[3].events).toHaveLength(1);
    expect(chain.steps[3].durationSeconds).toBeUndefined();
    const waiting = projectCallChain([event(1, "approval.required", {})]);
    expect(waiting.current).toEqual({
      label: "等待人工确认",
      state: "waiting",
    });
  });

  it("未知事件有受控摘要且不覆盖终态；delta不生成伪造分析步骤", () => {
    const unknown = event(3, "future.event", { content: "完整原文保留" });
    const chain = projectCallChain([
      event(1, "message.delta", { content: "回复" }),
      event(2, "run.status", { status: "SUCCEEDED" }),
      unknown,
    ]);
    expect(chain.steps).toHaveLength(2);
    expect(chain.steps[1].label).toBe("其它执行事件");
    expect(chain.steps[1].detail).toBe("future.event");
    expect(chain.rawEvents[1]).toBe(unknown);
    expect(chain.current).toEqual({ label: "运行已完成", state: "finished" });
    const missing = projectCallChain([
      event(1, "model.attempt.started", { call_index: "1" }),
    ]);
    expect(missing.steps[0].label).toBe("模型请求（序号未记录）");
    expect(
      projectCallChain([event(1, "run.status", { status: "UNKNOWN_FUTURE" })])
        .current?.state,
    ).toBe("unknown");
  });

  it.each(["SUCCEEDED", "WAITING_APPROVAL", "RECOVERY_PENDING"])(
    "%s后的未知状态与迟到delta不能解除停止边界",
    (status) => {
      const boundary = event(2, "run.status", { status });
      const unknown = event(3, "run.status", { status: "UNKNOWN_FUTURE" });
      const chain = projectCallChain([
        event(1, "tool.started", { tool_call_id: "pending" }),
        boundary,
        unknown,
        event(4, "message.delta", { content: "迟到正文" }),
      ]);
      expect(chain.current).toEqual(projectCallChain([boundary]).current);
      expect(chain.steps.every((step) => step.state !== "running")).toBe(true);
      expect(chain.steps[2].state).toBe("unknown");
      expect(chain.rawEvents).toContain(unknown);
    },
  );
});

it("纠正受理和应用事件保留明确证据，不覆盖当前模型或终态摘要", () => {
  const started = event(1, "model.attempt.started", { call_index: 1 });
  const queued = event(2, "message.steering.queued", {
    message_id: "correction",
  });
  const applied = event(3, "message.steering.applied", { through_sequence: 2 });
  const running = projectCallChain([started, queued, applied]);
  expect(running.current).toEqual({ label: "第1次模型请求", state: "running" });
  expect(running.steps.slice(1).map((step) => step.label)).toEqual([
    "纠正待加入上下文",
    "纠正已加入上下文",
  ]);
  expect(running.rawEvents).toEqual([started, queued, applied]);
  const stopped = projectCallChain([
    started,
    event(2, "run.status", { status: "CANCELLED" }),
    applied,
  ]);
  expect(stopped.current).toEqual({ label: "运行已取消", state: "recorded" });
});
