/** v2 特征边界；与后端具名声明对应，保留未知关键字供高级编辑诊断。 */
import { z } from "zod";
const object = z.record(z.string(), z.unknown());
export const featureWindowSchema = z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("none") }).passthrough(),
  z
    .object({
      kind: z.literal("rolling"),
      duration_seconds: z.number().int().positive().max(31536000),
      end_offset_seconds: z.number().int().min(0).max(31536000).default(0),
    })
    .passthrough(),
]);
export const featureFreshnessSchema = z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("not_applicable") }).passthrough(),
  z
    .object({
      kind: z.literal("bounded"),
      max_age_seconds: z.number().int().min(0).max(31536000),
    })
    .passthrough(),
]);
export const featureTemporalSchema = z.discriminatedUnion("kind", [
  z
    .object({
      kind: z.literal("source"),
      event_time_path: z.string(),
      available_at_path: z.string(),
      watermark_path: z.string(),
      window_start_path: z.string().nullable().optional(),
      window_end_path: z.string().nullable().optional(),
    })
    .passthrough(),
  z
    .object({ kind: z.literal("derived"), from_bindings: z.array(z.string()) })
    .passthrough(),
  z.object({ kind: z.literal("constant") }).passthrough(),
]);
export const featureDefinitionSchema = z
  .object({
    value_schema: object,
    unit: z.string(),
    window: featureWindowSchema,
    missing: z.enum(["fail", "allow_null"]),
    freshness: featureFreshnessSchema,
    temporal: featureTemporalSchema,
  })
  .passthrough();
export const temporalParameterSchema = z
  .object({
    feature: z.string(),
    value: z.enum(["as_of_time", "window_start", "window_end"]),
  })
  .passthrough();
export type FeatureDefinition = z.infer<typeof featureDefinitionSchema>;
export type TemporalParameter = z.infer<typeof temporalParameterSchema>;
