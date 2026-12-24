/** 版本化输出边界保留后端默认值，拒绝错误映射和可执行表达式。 */
import { expect, it } from "vitest";
import {
  outputTemplateSchema,
  outputValueSchema,
  resultOutputSchema,
} from "./resultOutputContracts";

it("精简输出配置补齐后端默认值，不把null固定值误判为空映射", () => {
  const output = resultOutputSchema.parse({
    id: "cache",
    kind: "redis",
    connection_ref: "cache",
    redis: {},
  });
  expect(output.redis?.ttl_seconds).toBe(604800);
  expect(output.statuses).toContain("SUCCEEDED");
  expect(outputValueSchema.safeParse({ literal: null }).success).toBe(true);
  expect(outputValueSchema.safeParse({}).success).toBe(false);
});

it("字段和模板只接受受限路径，拒绝代码或残缺占位符", () => {
  expect(
    outputTemplateSchema.safeParse("workflow:{source.items[0].id}:{result.score}")
      .success,
  ).toBe(true);
  expect(outputTemplateSchema.safeParse("workflow:{result.score").success).toBe(
    false,
  );
  expect(outputValueSchema.safeParse({ path: "result.score()" }).success).toBe(
    false,
  );
});

it("Hash缺映射和Sorted Set缺分数不能成为有效发布配置", () => {
  for (const data_type of ["hash", "zset"])
    expect(
      resultOutputSchema.safeParse({
        id: "cache",
        kind: "redis",
        connection_ref: "cache",
        redis: { data_type },
      }).success,
    ).toBe(false);
});
