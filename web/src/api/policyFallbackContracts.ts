/** 策略兜底边界只接受可持久化 JSON；完整 output_schema 由服务端统一验证。 */
import { z } from "zod";
import { resultSources } from "./generated/resultSources";

type JsonValue =
  | string
  | number
  | boolean
  | null
  | JsonValue[]
  | { [key: string]: JsonValue };
const jsonValue: z.ZodType<JsonValue> = z.lazy(() =>
  z.union([
    z.string(),
    z.number().finite(),
    z.boolean(),
    z.null(),
    z.array(jsonValue),
    z.record(z.string(), jsonValue),
  ]),
);
export const policyFallbackSchema = z
  .object({
    result: z.record(z.string(), jsonValue),
    business_id_field: z
      .string()
      .regex(/^[A-Za-z_][A-Za-z0-9_-]{0,63}$/)
      .optional(),
  })
  .strict()
  .refine(
    (fallback) =>
      !fallback.business_id_field ||
      !Object.hasOwn(fallback.result, fallback.business_id_field),
    {
      path: ["business_id_field"],
      message: "业务编号字段不能同时填写固定值。",
    },
  );
export const resultSourceSchema = z.enum(resultSources);
