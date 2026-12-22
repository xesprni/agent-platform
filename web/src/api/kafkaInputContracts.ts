/** Kafka 原始消息、固定映射与规范化 request 的独立传输契约。 */
import { z } from "zod";

const schemaObject = z.record(z.string(), z.unknown());
export const kafkaInputEntrySchema = z.object({
  trigger_id: z.string(),
  source_revision: z.number().int().positive(),
  source_schema: schemaObject,
  source_schema_digest: z.string(),
  cashier_withdraw_v1_site: z.string().min(1).max(120).optional(),
  request: z.object({
    request_id: z.string(),
    business_id: z.string(),
    subject_id: z.string(),
    event_time: z.string(),
  }),
  data: z.record(z.string(), z.string()),
});
export const kafkaInputsSchema = z.object({
  schema_version: z.literal(1),
  entries: z.array(kafkaInputEntrySchema),
});
export type KafkaInputEntry = z.infer<typeof kafkaInputEntrySchema>;
export const kafkaInputDiagnosticSchema = z.object({
  code: z.string(),
  source_pointer: z.string().nullable(),
  target_field: z.string().nullable(),
  schema_path: z.string().nullable(),
});
export const kafkaInputEvidenceSchema = z.object({
  schema_version: z.literal(1),
  policy_version: z.number().nullable(),
  bundle_digest: z.string().nullable(),
  trigger_revision: z.number(),
  trigger_schema_digest: z.string().nullable(),
  mapping_digest: z.string().nullable(),
  diagnostics: z.array(kafkaInputDiagnosticSchema),
});
export const kafkaInputSourceSummarySchema = z.object({
  trigger_id: z.string(),
  name: z.string(),
  topic: z.string(),
  revision: z.number().int(),
  enabled: z.boolean(),
  has_schema: z.boolean(),
  schema_digest: z.string().nullable(),
});
export const kafkaInputSourcePageSchema = z.object({
  change_id: z.string(),
  revision: z.number().int(),
  items: z.array(kafkaInputSourceSummarySchema),
  total: z.number().int(),
});
export const kafkaInputFieldSchema = z.object({
  pointer: z.string(),
  label: z.string(),
  types: z.array(z.string()),
  required: z.boolean(),
  description: z.string().nullable(),
});
export const kafkaInputSourceSchema = z.object({
  change_id: z.string(),
  revision: z.number().int(),
  trigger_id: z.string(),
  source_revision: z.number().int(),
  name: z.string(),
  topic: z.string(),
  enabled: z.boolean(),
  message_schema: schemaObject.nullable(),
  schema_digest: z.string().nullable(),
  fields: z.array(kafkaInputFieldSchema),
});
export const kafkaInputPreviewSchema = z.object({
  execution_status: z.literal("NOT_RUN"),
  valid: z.boolean(),
  request: schemaObject.nullable(),
  inputs: schemaObject.nullable(),
  diagnostics: z.array(kafkaInputDiagnosticSchema),
});
export type KafkaInputSource = z.infer<typeof kafkaInputSourceSchema>;
export type KafkaInputField = z.infer<typeof kafkaInputFieldSchema>;
export type KafkaInputPreview = z.infer<typeof kafkaInputPreviewSchema>;
export type KafkaInputDiagnostic = z.infer<typeof kafkaInputDiagnosticSchema>;
