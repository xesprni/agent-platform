/** 复用资源的公开配置与本地表单；秘密只保留在短期表单，不进入响应模型。 */
import { modelProtocol, type ModelProtocol } from "./modelProviders";
import { z } from "zod";
import {
  historicalModelCapabilityDefaults,
  modelContextWindowLimits,
  modelCapabilityDefaults,
} from "../../api/generated/resourceDefaults";
import type {
  CreateSkillRequest,
  UpdateSkillAssetRequest,
} from "../../api/requests";
import { skillTextFileSchema, type SkillPackageDraft } from "./skillPackage";
export type ResourceKind = "model-connections" | "mcp-connections" | "skills";
export const resourceLabels: Record<ResourceKind, string> = {
  "model-connections": "模型连接",
  "mcp-connections": "MCP 连接",
  skills: "技能",
};
/** 目录管理名称与具体资源名称分离，避免表单出现“创建管理”等文案。 */
export const resourceDirectoryLabels: Record<ResourceKind, string> = {
  "model-connections": "大模型管理",
  "mcp-connections": "MCP 连接管理",
  skills: "技能管理",
};
/** 资产响应按历史读取语义补缺；解析返回新对象，不改原始版本JSON。 */
export const capabilitiesSchema = z.object({
  streaming: z.boolean().default(historicalModelCapabilityDefaults.streaming),
  structured_output: z
    .boolean()
    .default(historicalModelCapabilityDefaults.structured_output),
  temperature: z
    .boolean()
    .default(historicalModelCapabilityDefaults.temperature),
  top_p: z.boolean().default(historicalModelCapabilityDefaults.top_p),
  context_window: z
    .number()
    .int()
    .safe()
    .min(modelContextWindowLimits.minimum)
    .nullable()
    .optional(),
});
export const assetSchema = z.object({
  id: z.string().min(1),
  name: z.string(),
  revision: z.number(),
  enabled: z.boolean(),
  deleted_at: z.string().nullable().optional(),
  // 历史资源可能来自旧表结构，空说明不能让整页目录解析失败并遮住默认 MCP。
  description: z
    .string()
    .nullish()
    .transform((value) => value ?? undefined),
  has_credential: z.boolean().optional(),
  provider: modelProtocol.optional(),
  preset_id: z.string().nullable().optional(),
  base_url: z.string().optional(),
  model_ids: z.array(z.string()).optional(),
  capabilities: capabilitiesSchema.optional(),
  model_capabilities: z.record(z.string(), capabilitiesSchema).optional(),
  url: z.string().optional(),
  transport: z.enum(["streamable_http", "sse"]).optional(),
  allowed_tools: z.array(z.string()).optional(),
  content: z.string().optional(),
  files: z.array(skillTextFileSchema).optional(),
  file_count: z.number().int().nonnegative().optional(),
  total_bytes: z.number().int().nonnegative().optional(),
});
export type Asset = z.infer<typeof assetSchema>;
export interface ResourceDraft {
  name: string;
  enabled: boolean;
  description: string;
  skillPackage: SkillPackageDraft;
  url: string;
  provider: ModelProtocol;
  preset_id: string;
  identifiers: string;
  transport: "streamable_http" | "sse";
  secret: string;
  capabilities: z.infer<typeof capabilitiesSchema>;
  model_capabilities: Record<string, z.infer<typeof capabilitiesSchema>>;
}
export function resourceDraft(asset?: Asset): ResourceDraft {
  return {
    name: asset?.name ?? "",
    enabled: asset?.enabled ?? true,
    description: asset?.description ?? "",
    skillPackage: { content: asset?.content ?? "", files: asset?.files ?? [] },
    url: asset?.base_url ?? asset?.url ?? "",
    provider: asset?.provider ?? "openai-compatible",
    preset_id: asset?.preset_id ?? (asset ? "" : "custom"),
    identifiers: (asset?.model_ids ?? asset?.allowed_tools ?? []).join(","),
    transport: asset?.transport ?? "streamable_http",
    secret: "",
    model_capabilities: asset?.model_capabilities ?? {},
    capabilities: asset?.capabilities ?? {
      ...(asset ? historicalModelCapabilityDefaults : modelCapabilityDefaults),
    },
  };
}
/** 编辑时空密钥表示保留服务端现有秘密，绝不发送空 credential 覆盖。 */
export function resourceCommand({
  kind,
  draft,
  asset,
}: {
  kind: ResourceKind;
  draft: ResourceDraft;
  asset?: Asset;
}): Record<string, unknown> {
  const common = {
    name: draft.name,
    ...(asset
      ? { enabled: draft.enabled, expected_revision: asset.revision }
      : {}),
  };
  const identifiers = draft.identifiers
    .split(",")
    .map((value) => value.trim())
    .filter(Boolean);
  if (kind === "skills") {
    const body = {
      name: draft.name,
      description: draft.description,
      content: draft.skillPackage.content,
      files: draft.skillPackage.files,
    };
    return asset
      ? ({
          ...body,
          expected_revision: asset.revision,
          enabled: draft.enabled,
        } satisfies UpdateSkillAssetRequest)
      : (body satisfies CreateSkillRequest);
  }
  if (kind === "model-connections")
    return {
      ...common,
      ...(draft.preset_id ? { preset_id: draft.preset_id } : {}),
      provider: draft.provider,
      base_url: draft.url,
      model_ids: identifiers,
      capabilities: draft.capabilities,
      model_capabilities: draft.model_capabilities,
      ...(draft.secret ? { credential: { api_key: draft.secret } } : {}),
    };
  return {
    ...common,
    url: draft.url,
    transport: draft.transport,
    allowed_tools: identifiers,
    ...(draft.secret ? { credential: { bearer_token: draft.secret } } : {}),
  };
}
