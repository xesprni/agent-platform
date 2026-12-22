/** 使用界面实际展示的 JSON 原文核验已发布、草稿、多个目标和平台通道的契约。 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { bundleSchema } from "../../../api/contracts";
import { resultOutputSchema } from "../../../api/resultOutputContracts";
import { chooseSelect } from "../../../test-support/select";
import { OutputMessageStructure } from "./OutputMessageStructure";

const bundle = bundleSchema.parse({
  schema_version: 2,
  graph: {
    nodes: [{ id: "out", kind: "output", config: {}, bindings: {} }],
    edges: [],
  },
  rules: {},
  operations: {},
  connections: {},
});
const wallet = resultOutputSchema.parse({
  id: "wallet",
  kind: "kafka",
  connection_ref: "broker",
  topic: "wallet_withdraw_risk_result_event",
  wallet_withdraw_v1_environment: "test",
  sources: ["KAFKA"],
});
afterEach(cleanup);
function openSchema() {
  fireEvent.click(screen.getByRole("button", { name: "输出消息结构" }));
}
function displayedSchema(container: HTMLElement, index = 0) {
  return JSON.parse(
    container.querySelectorAll("pre code")[index].textContent ?? "",
  );
}

it("发布的钱包版本直接展示可复制的完整 JSON Schema", () => {
  const { container } = render(
    <OutputMessageStructure bundle={{ ...bundle, outputs: [wallet] }} />,
  );
  openSchema();
  const schema = displayedSchema(container);
  expect(schema.$schema).toBe("https://json-schema.org/draft/2020-12/schema");
  expect(schema.required).toContain("payload");
  const payload = schema.properties.payload;
  expect(payload.required).toContain("withdraw_order_id");
  expect(payload.properties.withdraw_order_id.type).toBe("string");
  expect(payload.properties.riskResult.enum).toEqual(["REVIEW", "REJECT"]);
  expect(
    payload.properties.module_results.items.properties.decision_signal.enum,
  ).toEqual(["REVIEW", "REJECT"]);
  expect(screen.getByRole("button", { name: "复制内容" })).toBeVisible();
});

it("自定义消息按目标与所选版本显示已声明的 Schema", async () => {
  const custom = resultOutputSchema.parse({
    id: "orders",
    kind: "kafka",
    topic: "orders.v2",
    connection_ref: "broker",
    kafka: {
      key: { path: "event.business_id" },
      body: { ticket: { $path: "event.business_id" } },
      body_schema: {
        type: "object",
        properties: { ticket: { type: "string" } },
        required: ["ticket"],
      },
    },
  });
  const view = render(
    <OutputMessageStructure
      bundle={{ ...bundle, outputs: [wallet, custom] }}
    />,
  );
  openSchema();
  await chooseSelect("查看通道", "orders · orders.v2");
  expect(displayedSchema(view.container)).toEqual(custom.kafka?.body_schema);
  const next = {
    type: "object" as const,
    properties: { ticket: { type: "string", minLength: 1 } },
    required: ["ticket"],
  };
  const updated = resultOutputSchema.parse({
    ...custom,
    kafka: { ...custom.kafka, body_schema: next },
  });
  view.rerender(
    <OutputMessageStructure
      bundle={{ ...bundle, outputs: [wallet, updated] }}
    />,
  );
  expect(displayedSchema(view.container)).toEqual(next);
  view.rerender(
    <OutputMessageStructure bundle={{ ...bundle, outputs: [wallet] }} />,
  );
  expect(displayedSchema(view.container).properties.payload.required).toContain(
    "withdraw_order_id",
  );
});

it("平台通道按兜底和来源区分事件，同时保留业务约束的独立引用根", async () => {
  const view = render(<OutputMessageStructure bundle={bundle} />);
  openSchema();
  const original = displayedSchema(view.container);
  expect(original.properties.schema_version.const).toBe(1);
  expect(original.properties.business_id).toBeUndefined();
  await chooseSelect("查看通道", "策略投递目标");
  expect(displayedSchema(view.container).properties.business_id).toBeDefined();
  const outputSchema = {
    properties: { score: { $ref: "#/$defs/Score" } },
    $defs: { Score: { type: "integer" } },
  };
  view.rerender(
    <OutputMessageStructure
      bundle={{
        ...bundle,
        output_schema: outputSchema,
        fallback: { result: {} },
      }}
    />,
  );
  const envelope = displayedSchema(view.container);
  expect(envelope.properties.schema_version.const).toBe(2);
  expect(envelope.required).toContain("source_kind");
  expect(envelope.$defs.ResultSource.enum).toEqual([
    "EXECUTION",
    "FALLBACK",
    "NONE",
  ]);
  fireEvent.click(
    screen.getByRole("button", { name: "业务结果（result）JSON Schema" }),
  );
  expect(displayedSchema(view.container, 1)).toEqual(outputSchema);
});
