/** 版本化输出配置的运行时边界；字段含义与后端 ResultOutput 保持一致。 */
import { z } from "zod";
import { outputContractDefaults } from "./generated/outputDefaults";
export const outputKindSchema = z.enum(outputContractDefaults.kinds);
export const redisTypeSchema = z.enum(outputContractDefaults.redis_types);
export const outputSourceSchema = z.enum(outputContractDefaults.sources);
export const outputStatusSchema = z.enum(outputContractDefaults.statuses);
export const outputPathSchema = z
  .string()
  .max(outputContractDefaults.max_template_bytes)
  .regex(
    /^(source|result|event)(?:\.[A-Za-z0-9_-]+|\[\d+\])*$/,
    "使用 source、result 或 event 开头的字段路径。",
  );
export const outputTemplateSchema = z
  .string()
  .min(1)
  .refine((template) => {
    if (
      new TextEncoder().encode(template).length >
      outputContractDefaults.max_template_bytes
    )
      return false;
    const paths = [...template.matchAll(/\{([^{}]+)\}/g)];
    return (
      paths.every((match) => outputPathSchema.safeParse(match[1]).success) &&
      !/[{}]/.test(template.replace(/\{([^{}]+)\}/g, ""))
    );
  }, "模板占位符须完整，使用 source、result 或 event 字段路径。");
export const outputValueSchema = z.union([
  z.object({ path: outputPathSchema }).strict(),
  z
    .object({ literal: z.unknown() })
    .strict()
    .refine(
      (value) => Object.hasOwn(value, "literal"),
      "固定值必须包含 literal。",
    ),
]);
/** 策略保存正文与消费方 Schema。完整的模板语法和 JSON Schema 由后端统一验证。 */
export const kafkaOutputMappingSchema = z
  .object({
    key: outputValueSchema,
    body: z.record(z.string(), z.json()),
    body_schema: z.object({ type: z.literal("object") }).catchall(z.json()),
    sha256: z
      .object({
        source: z.string().startsWith("/"),
        target: z.string().startsWith("/"),
      })
      .strict()
      .optional(),
  })
  .strict();
export const redisOutputSchema = z
  .object({
    data_type: redisTypeSchema.default(outputContractDefaults.redis.data_type),
    key_template: outputTemplateSchema.default(
      outputContractDefaults.redis.key_template,
    ),
    value: outputValueSchema.optional(),
    fields: z
      .record(outputTemplateSchema, outputValueSchema)
      .refine(
        (fields) =>
          Object.keys(fields).length <= outputContractDefaults.max_fields,
      )
      .optional(),
    score: outputValueSchema.optional().nullable(),
    ttl_seconds: z
      .number()
      .int()
      .min(1)
      .max(31536000)
      .default(outputContractDefaults.redis.ttl_seconds),
  })
  .superRefine((redis, context) => {
    const mapped = redis.data_type === "hash" || redis.data_type === "stream";
    if (mapped !== Boolean(Object.keys(redis.fields ?? {}).length))
      context.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["fields"],
        message: "Hash / Stream 需要字段映射，其他类型不使用字段映射。",
      });
    if ((redis.data_type === "zset") !== (redis.score != null))
      context.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["score"],
        message: "Sorted Set 需要分数，其他类型不使用分数。",
      });
  });
const resultOutputFieldsSchema = z.object({
  id: z.string().regex(/^[A-Za-z][A-Za-z0-9_-]{0,63}$/),
  kind: outputKindSchema,
  kafka: kafkaOutputMappingSchema.nullable().optional(),
  wallet_withdraw_v1_environment: z
    .string()
    .regex(/^[A-Za-z0-9._-]{1,64}$/)
    .optional(),
  destination_id: z.string().min(1).max(36).nullable().optional(),
  connection_ref: z.string().min(1).max(128).nullable().optional(),
  sources: z
    .array(outputSourceSchema)
    .max(6)
    .default([...outputContractDefaults.result.sources]),
  statuses: z
    .array(outputStatusSchema)
    .min(1)
    .max(4)
    .default([...outputContractDefaults.result.statuses]),
  timeout_seconds: z
    .number()
    .int()
    .min(1)
    .max(120)
    .default(outputContractDefaults.result.timeout_seconds),
  max_attempts: z
    .number()
    .int()
    .min(1)
    .max(20)
    .default(outputContractDefaults.result.max_attempts),
  retry_deadline_seconds: z
    .number()
    .int()
    .min(30)
    .max(604800)
    .default(outputContractDefaults.result.retry_deadline_seconds),
  max_bytes: z
    .number()
    .int()
    .min(1024)
    .max(16777216)
    .default(outputContractDefaults.result.max_bytes),
  path: z.string().min(1).max(1024).nullable().optional(),
  topic: z
    .string()
    .min(1)
    .max(200)
    .regex(/^[A-Za-z0-9._-]+$/)
    .nullable()
    .optional(),
  redis: redisOutputSchema.nullable().optional(),
});
/** 两类读取共用字段及目标映射约束，仅历史 MySQL 连接引用保留兼容。 */
function validateOutputMappings(
  output: z.infer<typeof resultOutputFieldsSchema>,
  context: z.RefinementCtx,
): void {
  if (output.destination_id != null) {
    if (
      !["kafka", "http", "websocket"].includes(output.kind) ||
      output.connection_ref != null ||
      output.path != null ||
      output.topic != null ||
      output.redis != null ||
      output.kafka != null ||
      output.wallet_withdraw_v1_environment !== undefined
    )
      context.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["destination_id"],
        message: "引用独立目标时不配置连接、路径或 Topic。",
      });
    return;
  }
  if (
    output.path != null &&
    (!['http', 'websocket'].includes(output.kind) ||
      !output.path.startsWith('/') ||
      output.path.startsWith('//') ||
      /[\\?#]/.test(output.path) ||
      [...output.path].some((char) => char.charCodeAt(0) < 32))
  )
    context.addIssue({
      code: z.ZodIssueCode.custom,
      path: ["path"],
      message: "使用同一服务下的绝对路径，不含查询参数或片段。",
    });
  if (
    output.kafka != null &&
    (output.kind !== "kafka" ||
      output.wallet_withdraw_v1_environment !== undefined)
  )
    context.addIssue({
      code: z.ZodIssueCode.custom,
      path: ["kafka"],
      message: "自定义消息映射仅可用于 Kafka，一个目标只能选择一种消息格式。",
    });
  if (
    output.wallet_withdraw_v1_environment !== undefined &&
    (output.kind !== "kafka" ||
      output.sources.length !== 1 ||
      output.sources[0] !== "KAFKA")
  )
    context.addIssue({
      code: z.ZodIssueCode.custom,
      path: ["sources"],
      message: "历史订单结果只支持 Kafka 来源和 Kafka 目标。",
    });
  if ((output.kind === "kafka") !== (output.topic != null))
    context.addIssue({
      code: z.ZodIssueCode.custom,
      path: ["topic"],
      message: "Kafka 必须填写 Topic，其他目标不使用 Topic。",
    });
  if ((output.kind === "redis") !== (output.redis != null))
    context.addIssue({
      code: z.ZodIssueCode.custom,
      path: ["redis"],
      message: "Redis 目标必须配置 Redis 映射。",
    });
}

/** 当前草稿应用和提交使用严格契约，不能引用旧的外部 MySQL 输出连接。 */
export const resultOutputSchema = resultOutputFieldsSchema
  .superRefine(validateOutputMappings)
  .superRefine((output, context) => {
    if (
      output.destination_id == null &&
      (output.kind === "mysql") !== (output.connection_ref == null)
    )
      context.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["connection_ref"],
        message: "MySQL 保存到应用库；外部投递必须选择连接。",
      });
  });

/** 历史响应保留外部 MySQL 引用及扩展字段供查阅，禁止用此 schema 校验新提交。 */
export const resultOutputReadSchema = resultOutputFieldsSchema
  .passthrough()
  .superRefine(validateOutputMappings)
  .superRefine((output, context) => {
    if (
      output.destination_id == null &&
      output.kind !== "mysql" &&
      output.connection_ref == null
    )
      context.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["connection_ref"],
        message: "Kafka / Redis 必须选择连接。",
      });
  });
export type ResultOutput = z.infer<typeof resultOutputSchema>;
export type RedisOutput = z.infer<typeof redisOutputSchema>;
export type OutputValue = z.infer<typeof outputValueSchema>;
