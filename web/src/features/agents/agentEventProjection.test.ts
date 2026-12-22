/** 正文预算和重连高水位不依赖有限原始事件数组。 */
import { expect, it } from "vitest";
import { AgentEventProjection } from "./agentEventProjection";
import { AgentDefaults, type AgentEvent } from "./types";

function event(
  sequence: number,
  content: string,
  type = "message.delta",
): AgentEvent {
  return { id: `run:${sequence}`, sequence, type, payload: { content } };
}

it("超过500帧仍保留正文开头，被裁掉帧的重复回放也不再拼接或倒退游标", () => {
  const projection = new AgentEventProjection("run");
  for (let sequence = 1; sequence <= 600; sequence++)
    projection.accept(event(sequence, `${sequence},`));
  expect(projection.snapshot.events).toHaveLength(500);
  expect(projection.snapshot.events[0].sequence).toBe(101);
  expect(projection.snapshot.reply.content).toBe(
    Array.from({ length: 600 }, (_, index) => `${index + 1},`).join(""),
  );
  expect(projection.accept(event(1, "重复"))).toBe(false);
  expect(projection.cursor).toBe("run:600");
  expect(projection.snapshot.reply.content).not.toContain("重复");
});

it("同序号合成终态更新保留，持久completed权威覆盖且不接受其他run正文", () => {
  const projection = new AgentEventProjection("run");
  projection.accept(event(1, "中间说明"));
  projection.accept(event(2, "最终回复", "message.completed"));
  const status = {
    id: "run:2:status:SUCCEEDED",
    sequence: 2,
    type: "run.status",
    payload: { status: "SUCCEEDED", writer_stopped: false },
  };
  projection.accept(status);
  projection.accept({
    ...status,
    payload: { ...status.payload, writer_stopped: true },
  });
  expect(projection.snapshot.reply).toEqual({
    runId: "run",
    content: "最终回复",
    completed: true,
    truncated: false,
  });
  expect(projection.snapshot.events.at(-1)?.payload.writer_stopped).toBe(true);
  expect(projection.cursor).toBe("run:2");
  expect(projection.accept({ ...event(3, "其他运行"), id: "other:3" })).toBe(
    false,
  );
  projection.accept(event(3, "迟到正文"));
  expect(projection.snapshot.reply.content).toBe("最终回复");
});

it("预览正文有独立长度上限并标记截断，最终短回复可以重新替换", () => {
  const projection = new AgentEventProjection("run");
  projection.accept(
    event(1, "字".repeat(AgentDefaults.maxReplyCharacters - 1)),
  );
  projection.accept(event(2, "😀末尾"));
  expect(projection.snapshot.reply.content).toHaveLength(
    AgentDefaults.maxReplyCharacters - 1,
  );
  expect(projection.snapshot.reply.truncated).toBe(true);
  projection.accept(event(3, "后续正文".repeat(100)));
  expect(projection.snapshot.reply.content).toHaveLength(
    AgentDefaults.maxReplyCharacters - 1,
  );
  projection.accept(event(4, "权威最终回复", "message.completed"));
  expect(projection.snapshot.reply).toEqual({
    runId: "run",
    content: "权威最终回复",
    completed: true,
    truncated: false,
  });
});
