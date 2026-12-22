/** Workflow 可串联节点；服务端仍验证工具权限、已发布修订和执行预算。 */
import { z } from "zod";
import { llmConfigSchema, defaultLlmConfig } from "./llmContracts";
export const workflowToolSchema = z.object({
  name: z.string().max(128).default(""),
  tools: llmConfigSchema.shape.tools,
  permissions: llmConfigSchema.shape.permissions,
  timeout_seconds: z.number().int().min(1).max(300).default(120),
});
export const workflowAgentSchema = z.object({
  profile_id: z.string().max(36).default(""),
  revision: z.number().int().positive().default(1),
  task_template: z.string().max(16000).default("{input}"),
  timeout_seconds: z.number().int().min(1).max(300).default(120),
});
export function defaultWorkflowTool() {
  const config = defaultLlmConfig();
  return workflowToolSchema.parse({
    tools: config.tools,
    permissions: config.permissions,
  });
}
export const workflowPolicySchema = z.object({
  policy_id: z.string().max(36).default(""),
  version: z.number().int().positive().default(1),
  timeout_seconds: z.number().int().min(1).max(300).default(120),
});
