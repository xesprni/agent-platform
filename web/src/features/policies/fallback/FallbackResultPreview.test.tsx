/** 核验操作员看到的兜底消息契约、编号路径和实际配置的投递范围。 */
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { outputContractDefaults } from "../../../api/generated/outputDefaults";
import { resultOutputSchema } from "../../../api/resultOutputContracts";
import { chooseSelect } from "../../../test-support/select";
import { emptyBundle } from "../api";
import { FallbackResultPreview } from "./FallbackResultPreview";

afterEach(cleanup);
const bundle = {
  ...emptyBundle(),
  fallback: {
    result: { decision: "REVIEW", score: 60 },
    business_id_field: "withdraw_order_id",
  },
};
const wallet = resultOutputSchema.parse({
  kind: "kafka",
  id: "wallet",
  connection_ref: "broker",
  topic: "wallet_withdraw_risk_result_event",
  statuses: ["SUCCEEDED", "FAILED", "TIMED_OUT"],
  sources: ["KAFKA"],
  kafka: outputContractDefaults.legacy_wallet_mapping,
});

function displayedJson(region: HTMLElement) {
  return JSON.parse(region.querySelector("pre code")?.textContent ?? "");
}

it.each(["策略映射", "历史钱包格式"])(
  "%s 在失败和超时显示钱包的同一份 Schema 与订单路径",
  (format) => {
    const target =
      format === "策略映射"
        ? wallet
        : resultOutputSchema.parse({
            ...wallet,
            kafka: undefined,
            wallet_withdraw_v1_environment: "stage",
          });
    render(
      <FallbackResultPreview
        bundle={{ ...bundle, outputs: [target] }}
        pending={false}
      />,
    );
    const region = screen.getByRole("region", { name: "Kafka 兜底消息" });
    expect(region).toHaveTextContent(
      "wallet_withdraw_risk_result_event · 失败、超时",
    );
    for (const path of [
      "payload.withdraw_order_id",
      "payload.order_id",
      "idempotency_key",
    ])
      expect(within(region).getByText(path)).toBeVisible();
    const schema = displayedJson(region);
    expect(schema).toEqual(wallet.kafka?.body_schema);
    expect(schema.properties).not.toHaveProperty("withdraw_order_id");
    expect(schema.properties.payload.required).toContain("withdraw_order_id");
    expect(schema.properties.payload.properties.withdraw_order_id.type).toBe(
      "string",
    );
    expect(
      screen.queryByText("<本次运行的业务 ID>", { exact: false }),
    ).toBeNull();
    fireEvent.click(
      screen.getByRole("button", { name: "查看 Kafka 正文映射模板" }),
    );
    const body = displayedJson(
      screen.getByRole("region", { name: "查看 Kafka 正文映射模板" }),
    );
    expect(body).not.toHaveProperty("withdraw_order_id");
    expect(body.payload.withdraw_order_id).toEqual({
      $path: "event.business_id",
    });
    expect(body.metadata.environment).toBe(
      format === "历史钱包格式" ? "stage" : "test",
    );
    fireEvent.click(
      screen.getByRole("button", { name: "查看策略内部兜底结果" }),
    );
    expect(
      displayedJson(
        screen.getByRole("region", { name: "查看策略内部兜底结果" }),
      ),
    ).toEqual({
      ...bundle.fallback.result,
      withdraw_order_id: "<本次运行的业务 ID>",
    });
  },
);

it("按目标和版本切换，只展示接收兜底的 Kafka 契约", async () => {
  const custom = resultOutputSchema.parse({
    ...wallet,
    id: "claims",
    topic: "claims.review",
    statuses: ["TIMED_OUT"],
    kafka: {
      key: { path: "event.business_id" },
      body: {
        records: [{ "claim.id": { $path: "result.claim_id" } }],
        original: { $path: "result" },
        example: { $literal: { $path: "event.business_id" } },
        conditional: {
          $path: "event.execution_status",
          $cases: { FAILED: { $path: "event.business_id" } },
        },
      },
      body_schema: { type: "object", required: ["records"] },
    },
  });
  const platform = resultOutputSchema.parse({
    ...wallet,
    id: "platform",
    topic: "events",
    kafka: undefined,
  });
  const successOnly = resultOutputSchema.parse({
    ...wallet,
    id: "success",
    topic: "only.success",
    statuses: ["SUCCEEDED"],
  });
  const policy = {
    ...bundle,
    fallback: { result: {}, business_id_field: "claim_id" },
  };
  const view = render(
    <FallbackResultPreview
      bundle={{ ...policy, outputs: [successOnly, wallet, custom, platform] }}
      pending={false}
    />,
  );
  expect(screen.queryByText(/only\.success/)).toBeNull();
  await chooseSelect("兜底消息投递目标", "claims · claims.review");
  const region = screen.getByRole("region", { name: "Kafka 兜底消息" });
  expect(region).toHaveTextContent("claims.review · 超时");
  expect(screen.getByText('records[0]["claim.id"]')).toBeVisible();
  expect(screen.getByText("original.claim_id")).toBeVisible();
  expect(screen.queryByText("example")).toBeNull();
  expect(screen.queryByText("conditional")).toBeNull();
  expect(displayedJson(region)).toEqual(custom.kafka?.body_schema);
  expect(screen.queryByText("payload.withdraw_order_id")).toBeNull();
  view.rerender(
    <FallbackResultPreview
      bundle={{ ...policy, outputs: [platform] }}
      pending={false}
    />,
  );
  expect(screen.getByText("result.claim_id")).toBeVisible();
  expect(displayedJson(region).properties.schema_version.const).toBe(2);
  expect(
    screen.queryByRole("button", { name: "查看 Kafka 正文映射模板" }),
  ).toBeNull();
  view.rerender(
    <FallbackResultPreview
      bundle={{ ...policy, outputs: [successOnly] }}
      pending={false}
    />,
  );
  expect(screen.queryByRole("region", { name: "Kafka 兜底消息" })).toBeNull();
  expect(
    displayedJson(screen.getByRole("region", { name: "策略内部兜底结果" })),
  ).toEqual({
    claim_id: "<本次运行的业务 ID>",
  });
});
