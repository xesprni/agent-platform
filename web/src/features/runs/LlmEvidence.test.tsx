/** 原始回执、未知状态和历史复用均作为证据事实展示，不伪造成功或 usage。 */
import { afterEach, expect, it } from "vitest";
import { cleanup, screen } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import { chooseSelect } from "../../test-support/select";
import { NodeTrace } from "./NodeTrace";
afterEach(cleanup);
it("展示模型与工具链，未知结果与未知 usage 明确区分，回放标记无外部调用", async () => {
  render(
    <NodeTrace
      value={{
        trace: [
          {
            node_id: "llm",
            status: "unavailable",
            evidence_key: "final",
            llm_evidence: {
              model_id: "reviewer",
              model_connection_id: "model",
              model_revision: 2,
              output_mode: "text",
              skills: [{ asset_id: "skill", revision: 3, digest: "abc" }],
              model_calls: 1,
              tool_calls: 1,
              total_tokens: null,
              reused: true,
              steps: [
                {
                  kind: "model",
                  index: 0,
                  name: "reviewer",
                  status: "completed",
                  elapsed_ms: 10,
                  evidence_key: "model-step",
                  input: { messages: [{ role: "user", content: "review" }] },
                  output: { tool_calls: [] },
                  error_code: null,
                },
                {
                  kind: "tool",
                  index: 1,
                  name: "database.execute",
                  status: "unknown",
                  elapsed_ms: null,
                  evidence_key: "receipt",
                  input: { sql: "insert into audit values (1)" },
                  output: { receipt_id: "receipt" },
                  error_code: "DATABASE_RESULT_UNKNOWN",
                },
              ],
            },
          },
        ],
      }}
    />,
  );
  expect(screen.getByText("未知（模型未提供完整 usage）")).toBeVisible();
  expect(screen.getByText("复用历史快照（未调用外部服务）")).toBeVisible();
  await chooseSelect("选择 LLM 调用步骤", /database.execute · 结果未知/);
  expect(screen.getByText("DATABASE_RESULT_UNKNOWN")).toBeVisible();
  expect(
    screen.getByText("外部调用结果未知；没有按失败自动重发。"),
  ).toBeVisible();
});
it("未知证据结构保留原始记录", () => {
  render(
    <NodeTrace
      value={{
        trace: [
          {
            node_id: "llm",
            status: "failed",
            llm_evidence: { future: "new contract" },
          },
        ],
      }}
    />,
  );
  expect(screen.getByText("LLM 原始证据（结构未识别）")).toBeVisible();
});
