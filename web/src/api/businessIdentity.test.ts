/** 客户端保持编号原值，长度来自生成协议，非法编号不能进入业务请求。 */
import { expect, it } from "vitest";
import { businessIdError, businessIdSchema } from "./businessIdentity";
import { businessIdConstraints } from "./generated/businessIdentity";
import { runSchema } from "./contracts";

it.each(["Order-001", "order-001", "000001", "申请单甲"])(
  "有效业务编号%s保留原值",
  (value) => {
    expect(businessIdSchema.parse(value)).toBe(value);
  },
);

it.each(["", " ", " x", "x ", "x\n", "x\u200b", "x\uE000", 123, null])(
  "拒绝无效业务编号%j",
  (value) => {
    expect(businessIdSchema.safeParse(value).success).toBe(false);
  },
);

it("字符数量遵循后端约束，超长不静默截断", () => {
  const exact = "业".repeat(businessIdConstraints.maxLength);
  expect(businessIdSchema.parse(exact)).toBe(exact);
  expect(businessIdError(exact + "务")).toContain(
    String(businessIdConstraints.maxLength),
  );
});

it("运行响应明确区分历史null和协议缺失", () => {
  expect(
    runSchema.parse({ id: "old-run", status: "SUCCEEDED", business_id: null })
      .business_id,
  ).toBeNull();
  expect(
    runSchema.safeParse({ id: "bad-run", status: "SUCCEEDED" }).success,
  ).toBe(false);
});
