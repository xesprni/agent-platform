/** 策略 LLM 的公开配置边界；默认值与预算取自后端生成文件，不承载执行身份。 */
import { z } from "zod";
import {
  llmDefaults,
  llmLimits,
  llmTextLimits,
  llmMaxSkills,
} from "./generated/llmDefaults";
import { agentToolLimits } from "./generated/agentToolLimits";
import {
  databaseBindingsSchema,
  dorisBindingSchema,
  listResourceScopeSchema,
  skillResourceScopeSchema,
} from "./toolBindingContracts";
const integer = (field: keyof typeof llmLimits) =>
  z
    .number()
    .int()
    .min(llmLimits[field].minimum)
    .max(llmLimits[field].maximum)
    .default(llmLimits[field].default);
const uniqueNames = z
  .array(z.string().trim().min(1))
  .refine((values) => new Set(values).size === values.length, "不能重复选择");
export const policyAssetBindingSchema = z
  .object({
    asset_id: z.string().min(1).max(36),
    revision: z.number().int().positive(),
    digest: z.string().regex(/^[a-f0-9]{64}$/),
    config: z.record(z.string(), z.unknown()),
  })
  .strict();
export type PolicyAssetBinding = z.infer<typeof policyAssetBindingSchema>;
export const llmConfigSchema = z
  .object({
    model_ref: z
      .string()
      .max(llmTextLimits.model_ref)
      .default(llmDefaults.model_ref),
    model_id: z
      .string()
      .max(llmTextLimits.model_id)
      .default(llmDefaults.model_id),
    system_prompt: z
      .string()
      .max(llmTextLimits.system_prompt)
      .default(llmDefaults.system_prompt),
    task_template: z
      .string()
      .max(llmTextLimits.task_template)
      .default(llmDefaults.task_template),
    output_mode: z.enum(["text", "json_schema"]).default("text"),
    skills: z.array(z.string().min(1)).max(llmMaxSkills).default([]),
    tools: z
      .object({
        builtin: uniqueNames
          .refine(
            (values) => values.length <= agentToolLimits.maxBuiltins,
            "工具数量超限",
          )
          .default([]),
        doris_connections: z.array(dorisBindingSchema).default([]),
        database_connections: databaseBindingsSchema.default([]),
      })
      .strict()
      .prefault({}),
    permissions: z
      .object({
        policy_scope: z.enum(["selected", "tenant"]).default("selected"),
        policy_ids: z.array(z.string()).default([]),
        connection_ids: z.array(z.string()).default([]),
        list_scope: listResourceScopeSchema.default({
          mode: "selected",
          list_ids: [],
        }),
        skill_scope: skillResourceScopeSchema.default({
          mode: "selected",
          skill_ids: [],
        }),
      })
      .strict()
      .prefault({}),
    request_timeout_seconds: integer("request_timeout_seconds"),
    timeout_seconds: integer("timeout_seconds"),
    max_output_tokens: integer("max_output_tokens"),
    max_model_calls: integer("max_model_calls"),
    max_tool_calls: integer("max_tool_calls"),
    max_tokens: integer("max_tokens"),
    temperature: z.number().min(0).max(2).nullable().default(null),
    top_p: z.number().positive().max(1).nullable().default(null),
  })
  .strict()
  .superRefine((value, context) => {
    if (value.max_output_tokens > value.max_tokens)
      context.addIssue({
        code: "custom",
        path: ["max_output_tokens"],
        message: "单次输出 token 不能超过节点总 token 预算",
      });
    if (new Set(value.skills).size !== value.skills.length)
      context.addIssue({
        code: "custom",
        path: ["skills"],
        message: "Skill 不能重复",
      });
  });
export type PolicyLlmConfig = z.infer<typeof llmConfigSchema>;
export function defaultLlmConfig(): PolicyLlmConfig {
  return llmConfigSchema.parse(llmDefaults);
}
export const llmToolCatalogSchema = z.object({
  default_mcp: z.string().nullish(),
  items: z.array(
    z.object({
      name: z.string(),
      description: z.string(),
      permissions: z.array(z.string()),
      side_effect: z.boolean(),
      available: z.boolean(),
      unavailable_reason: z.string().nullable(),
      input_schema: z.record(z.string(), z.unknown()),
    }),
  ),
  total: z.number().int().nonnegative(),
  offset: z.number().int().nonnegative(),
  limit: z.number().int().positive(),
});
