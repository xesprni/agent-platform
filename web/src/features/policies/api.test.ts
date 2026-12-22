/** 历史输出可读但不可作为当前写入，避免成功 HTTP 响应被新发布规则误拒绝。 */
import { afterEach, expect, it, vi } from "vitest";
import { errorMessage, ResponseContractError } from "../../api/client";
import { bundleReadSchema, bundleSchema } from "../../api/contracts";
import { resultOutputSchema } from "../../api/resultOutputContracts";
import { emptyBundle, policyApi } from "./api";

function historicalChange() {
  return {
    id: "historical-change",
    policy_id: "policy",
    revision: 1,
    status: "PUBLISHED",
    base_version: null,
    content_digest: "original-published-digest",
    bundle: {
      ...emptyBundle(),
      outputs: [
        {
          ...resultOutputSchema.parse({ id: "archive", kind: "mysql" }),
          connection_ref: "legacy-mysql",
          historical_note: "原版本字段",
        },
      ],
    },
  };
}
afterEach(() => vi.unstubAllGlobals());

it("HTTP200历史详情和列表保留旧MySQL引用、扩展字段及发布摘要", async () => {
  const original = historicalChange();
  const before = structuredClone(original);
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      Response.json(
        url.includes("?policy_id=")
          ? { items: [original], total: 1 }
          : original,
      ),
    ),
  );
  const detail = await policyApi.change(original.id);
  const list = await policyApi.changes(original.policy_id);
  expect(detail.bundle).toEqual(before.bundle);
  expect(list.items[0].bundle).toEqual(before.bundle);
  expect(detail.content_digest).toBe(before.content_digest);
  expect(original).toEqual(before);
  expect(bundleSchema.safeParse(detail.bundle).success).toBe(false);
});

it("当前保存和新建拒绝历史引用，显示字段原因且不发送写请求", async () => {
  const bundle = bundleReadSchema.parse(historicalChange().bundle);
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  for (const save of [
    () => policyApi.save("candidate", 1, bundle),
    () => policyApi.createChange("policy", bundle, 1),
  ]) {
    const error = await save().catch((cause: unknown) => cause);
    expect(errorMessage(error)).toContain("outputs.0.connection_ref");
    expect(errorMessage(error)).toContain("MySQL 保存到应用库");
    expect(error).not.toBeInstanceOf(ResponseContractError);
  }
  expect(fetch).not.toHaveBeenCalled();
});

it("历史兼容仅放宽MySQL目标关系，不放宽字段类型或Kafka连接要求", async () => {
  const original = historicalChange();
  expect(
    bundleReadSchema.safeParse({
      ...original.bundle,
      outputs: [{ ...original.bundle.outputs[0], connection_ref: 3 }],
    }).success,
  ).toBe(false);
  expect(
    bundleReadSchema.safeParse({
      ...original.bundle,
      outputs: [{ id: "events", kind: "kafka", topic: "events" }],
    }).success,
  ).toBe(false);
  expect(
    bundleReadSchema.safeParse({
      ...original.bundle,
      outputs: [
        {
          id: "archive",
          kind: "mysql",
          connection_ref: "legacy",
          topic: "wrong",
        },
      ],
    }).success,
  ).toBe(false);
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({
        ...original,
        bundle: {
          ...original.bundle,
          outputs: [{ ...original.bundle.outputs[0], connection_ref: 3 }],
        },
      }),
    ),
  );
  await expect(policyApi.change(original.id)).rejects.toBeInstanceOf(
    ResponseContractError,
  );
});

it("校验当前应用库输出后按原正文提交，不补写解析默认值", async () => {
  const bundle = {
    ...emptyBundle(),
    outputs: [
      {
        id: "archive",
        kind: "mysql" as const,
        sources: [],
        statuses: ["SUCCEEDED" as const],
        timeout_seconds: 10,
        max_attempts: 2,
        retry_deadline_seconds: 60,
        max_bytes: 1024,
      },
    ],
  };
  const fetch = vi.fn<typeof globalThis.fetch>(async () =>
    Response.json({ ...historicalChange(), status: "DRAFT", bundle }),
  );
  vi.stubGlobal("fetch", fetch);
  await policyApi.save("candidate", 2, bundle);
  const request = fetch.mock.calls[0]?.[1];
  expect(request).toBeDefined();
  expect(JSON.parse(String(request?.body))).toEqual({
    expected_revision: 2,
    bundle,
  });
  expect(Object.hasOwn(bundle.outputs[0], "connection_ref")).toBe(false);
});
