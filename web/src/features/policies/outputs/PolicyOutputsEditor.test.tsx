/** Redis配置通过具体字段完成，用户未应用JSON或字段名保留在草稿保护中。 */
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { chooseSelect } from "../../../test-support/select";
import type { PolicyBundle } from "../../../api/contracts";
import { resultOutputSchema } from "../../../api/resultOutputContracts";
import { PolicyOutputsEditor } from "./PolicyOutputsEditor";
const initial: PolicyBundle = {
  schema_version: 2,
  graph: {
    nodes: [{ id: "output", kind: "output", config: {}, bindings: {} }],
    edges: [],
  },
  rules: {},
  operations: {},
  connections: {
    cache: {
      id: "redis-1",
      revision: 2,
      kind: "redis",
      config: { host: "redis.local", port: 6379 },
    },
  },
  input_schema: {},
  output_schema: {},
};
function Editor({ initialBundle = initial }: { initialBundle?: PolicyBundle }) {
  const [bundle, setBundle] = useState(initialBundle);
  return (
    <>
      <PolicyOutputsEditor
        bundle={bundle}
        onChange={setBundle}
        disabled={false}
      />
      <output data-testid="bundle">{JSON.stringify(bundle)}</output>
    </>
  );
}
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
function draft(): PolicyBundle {
  return JSON.parse(screen.getByTestId("bundle").textContent ?? "{}");
}
it("Redis key和值允许来源/结果路径，输出引用固定连接修订", async () => {
  render(<Editor />);
  await chooseSelect("新增目标类型", "Redis");
  fireEvent.click(screen.getByRole("button", { name: "添加输出目标" }));
  await chooseSelect("包内固定连接", "cache · redis r2");
  fireEvent.change(screen.getByLabelText("Redis Key 模板"), {
    target: { value: "workflow:{source.customer.id}:{result.level}" },
  });
  fireEvent.change(screen.getByLabelText("值字段路径"), {
    target: { value: "result.score" },
  });
  expect(draft().outputs?.[0]).toMatchObject({
    kind: "redis",
    connection_ref: "cache",
    redis: {
      key_template: "workflow:{source.customer.id}:{result.level}",
      value: { path: "result.score" },
      ttl_seconds: 604800,
    },
  });
});
it("Hash字段支持动态名称与结果绑定，切类型不发送null值", async () => {
  render(<Editor />);
  await chooseSelect("新增目标类型", "Redis");
  fireEvent.click(screen.getByRole("button", { name: "添加输出目标" }));
  await chooseSelect("Redis 数据类型", "Hash · 字段映射");
  fireEvent.change(screen.getByLabelText("新增 Redis 字段名 / 模板"), {
    target: { value: "score:{source.subject_id}" },
  });
  fireEvent.click(screen.getByRole("button", { name: "添加字段映射" }));
  fireEvent.change(screen.getByLabelText("score:{source.subject_id}字段路径"), {
    target: { value: "result.score" },
  });
  expect(draft().outputs?.[0].redis).toMatchObject({
    data_type: "hash",
    value: { path: "result" },
    fields: { "score:{source.subject_id}": { path: "result.score" } },
  });
});
it("ZSet显式配置成员与分数，多目标保存各自类型", async () => {
  render(<Editor />);
  await chooseSelect("新增目标类型", "Redis");
  fireEvent.click(screen.getByRole("button", { name: "添加输出目标" }));
  await chooseSelect("Redis 数据类型", "Sorted Set · 成员与分数");
  fireEvent.change(screen.getByLabelText("成员字段路径"), {
    target: { value: "source.subject_id" },
  });
  fireEvent.change(screen.getByLabelText("分数字段路径"), {
    target: { value: "result.score" },
  });
  await chooseSelect("新增目标类型", "MySQL 结果表");
  fireEvent.click(screen.getByRole("button", { name: "添加输出目标" }));
  const outputs = draft().outputs;
  expect(outputs).toHaveLength(2);
  expect(outputs?.[0].redis).toMatchObject({
    data_type: "zset",
    score: { path: "result.score" },
    value: { path: "source.subject_id" },
  });
  expect(outputs?.[1].kind).toBe("mysql");
});

it("MySQL结果直接保存应用库，不需要连接并通过字段校验", async () => {
  render(<Editor />);
  await chooseSelect("新增目标类型", "MySQL 结果表");
  fireEvent.click(screen.getByRole("button", { name: "添加输出目标" }));
  const output = draft().outputs?.[0];
  expect(output?.connection_ref).toBeUndefined();
  expect(resultOutputSchema.safeParse(output).success).toBe(true);
  expect(screen.queryByLabelText("包内固定连接")).not.toBeInTheDocument();
  expect(screen.getByText(/保存到应用数据库的结果表/)).toBeInTheDocument();
  expect(
    resultOutputSchema.safeParse({ ...output, connection_ref: "old-external" })
      .success,
  ).toBe(false);
});

it("历史MySQL明确纠正仅改变当前草稿引用并保留预算、其他目标及原对象", () => {
  const legacy = {
    ...resultOutputSchema.parse({
      id: "legacy",
      kind: "mysql",
      max_attempts: 7,
    }),
    connection_ref: "legacy-mysql",
  };
  const initialBundle = {
    ...initial,
    outputs: [legacy, resultOutputSchema.parse({ id: "other", kind: "mysql" })],
  };
  const original = structuredClone(initialBundle);
  render(<Editor initialBundle={initialBundle} />);
  expect(screen.getByText("legacy-mysql")).toBeVisible();
  expect(draft().outputs?.[0].connection_ref).toBe("legacy-mysql");
  fireEvent.click(screen.getByRole("button", { name: "改为应用库输出" }));
  const expected: (typeof initialBundle.outputs)[number] = { ...legacy };
  delete expected.connection_ref;
  expect(draft().outputs?.[0]).toEqual(expected);
  expect(resultOutputSchema.safeParse(draft().outputs?.[0]).success).toBe(true);
  expect(draft().outputs?.[1]).toEqual(original.outputs[1]);
  expect(draft().connections).toEqual(original.connections);
  expect(initialBundle).toEqual(original);
});

it("已发布只读历史展示原连接，不能纠正或触发草稿变更", () => {
  const bundle = {
    ...initial,
    outputs: [
      {
        ...resultOutputSchema.parse({ id: "legacy", kind: "mysql" }),
        connection_ref: "legacy-mysql",
      },
    ],
  };
  const onChange = vi.fn();
  render(<PolicyOutputsEditor bundle={bundle} disabled onChange={onChange} />);
  expect(screen.getByText("legacy-mysql")).toBeVisible();
  const correct = screen.getByRole("button", { name: "改为应用库输出" });
  expect(correct).toBeDisabled();
  expect(
    screen.queryByText(/请补齐目标编号及输出字段/),
  ).not.toBeInTheDocument();
  fireEvent.click(correct);
  expect(onChange).not.toHaveBeenCalled();
  expect(bundle.outputs[0].connection_ref).toBe("legacy-mysql");
});
it("将历史钱包映射复制到草稿，保留环境、订单键、来源和投递范围", () => {
  const legacy = resultOutputSchema.parse({
    id: "wallet",
    kind: "kafka",
    topic: "wallet.v1",
    connection_ref: "kafka",
    sources: ["KAFKA"],
    statuses: ["SUCCEEDED", "FAILED"],
    wallet_withdraw_v1_environment: "staging",
  });
  render(<Editor initialBundle={{ ...initial, outputs: [legacy] }} />);
  fireEvent.click(screen.getByRole("button", { name: "Kafka 消息映射" }));
  fireEvent.click(
    screen.getByRole("button", { name: "将此格式复制到策略映射" }),
  );
  const mapped = draft().outputs?.[0];
  expect(mapped).toMatchObject({
    sources: ["KAFKA"],
    statuses: ["SUCCEEDED", "FAILED"],
    topic: "wallet.v1",
    kafka: {
      key: { path: "event.business_id" },
      body: {
        metadata: { environment: "staging" },
        payload: { withdraw_order_id: { $path: "event.business_id" } },
      },
      body_schema: {
        properties: {
          payload: { properties: { withdraw_order_id: { type: "string" } } },
        },
      },
    },
  });
  expect(mapped?.wallet_withdraw_v1_environment).toBeUndefined();
  expect(legacy.kafka).toBeUndefined();
  expect(resultOutputSchema.safeParse(mapped).success).toBe(true);
});

it("新 HTTP 输出只引用独立目标，不在 Workflow 编辑地址或重试预算", async () => {
  const target = {
    id: "target-id",
    name: "独立回调",
    description: "",
    kind: "http",
    enabled: true,
    revision: 1,
    active_version: 2,
    configuration: {
      kind: "http",
      url: "https://example.com/results",
      timeout_seconds: 10,
      max_attempts: 5,
      retry_deadline_seconds: 86400,
      max_bytes: 1048576,
    },
    authentication_configured: true,
    created_at: "2026-12-05T01:00:00Z",
    updated_at: "2026-12-05T01:00:00Z",
    deleted_at: null,
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input) =>
      Response.json(
        String(input).includes("/delivery-destinations?")
          ? { total: 1, items: [target] }
          : target,
      ),
    ),
  );
  render(<Editor />);
  await chooseSelect("新增目标类型", "Http API Callback");
  fireEvent.click(screen.getByRole("button", { name: "添加输出目标" }));
  await chooseSelect("引用投递目标", "独立回调");
  expect(draft().outputs?.[0]).toMatchObject({
    kind: "http",
    destination_id: "target-id",
  });
  expect(draft().outputs?.[0]).not.toHaveProperty("connection_ref");
  expect(draft().outputs?.[0]).not.toHaveProperty("path");
  expect(screen.queryByLabelText("HTTP 回调路径")).not.toBeInTheDocument();
  expect(screen.queryByLabelText("包内固定连接")).not.toBeInTheDocument();
  expect(resultOutputSchema.safeParse(draft().outputs?.[0]).success).toBe(true);
});
