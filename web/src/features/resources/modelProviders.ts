import { modelCapabilityDefaults } from "../../api/generated/resourceDefaults";
import { z } from "zod";
import type { components } from "../../api/generated/openapi";
import type { Asset, ResourceDraft } from "./types";

export const modelProtocol = z.enum([
  "openai",
  "openai-compatible",
  "anthropic",
]);
export type ModelProtocol = z.infer<typeof modelProtocol>;
export const protocolLabels: Record<ModelProtocol, string> = {
  openai: "OpenAI",
  "openai-compatible": "OpenAI 兼容",
  anthropic: "Anthropic Messages",
};
const httpsLink = z.url().refine((v) => v.startsWith("https://"));
export const modelProviderCatalog = z.object({
  items: z.array(
    z.object({
      id: z.string().min(1),
      name: z.string().min(1),
      provider: modelProtocol,
      base_url: z.string().nullable(),
      model_hint: z.string(),
      auth_hint: z.string(),
      docs_url: httpsLink.nullable(),
      console_url: httpsLink.nullable(),
      region_hint: z.string().nullable(),
      connection_count: z.number().int().nonnegative(),
    }),
  ),
}) satisfies z.ZodType<components["schemas"]["ModelProviderList"]>;
export type ModelPreset = z.infer<typeof modelProviderCatalog>["items"][number];

export function savedPreset(asset: Asset, presets: ModelPreset[]) {
  if (asset.preset_id)
    return presets.find((item) => item.id === asset.preset_id);
  const base = asset.base_url?.replace(/\/+$/, "");
  if (!base) return;
  const matches = presets.filter(
    (item) =>
      item.base_url?.replace(/\/+$/, "") === base &&
      (item.provider === "anthropic") === (asset.provider === "anthropic"),
  );
  if (matches.length === 1) return matches[0];
}

export function applyModelPreset(
  previous: ResourceDraft,
  preset: ModelPreset,
): ResourceDraft {
  return {
    ...previous,
    preset_id: preset.id,
    provider: preset.provider,
    url: preset.base_url ?? "",
    identifiers: "",
    model_capabilities: {},
    capabilities: { ...modelCapabilityDefaults },
    secret: "",
  };
}

export function changedModelEndpoint(asset: Asset, draft: ResourceDraft) {
  if (asset.provider && draft.provider !== asset.provider) return true;
  try {
    return new URL(asset.base_url ?? "").origin !== new URL(draft.url).origin;
  } catch {
    return draft.url.trim() !== (asset.base_url ?? "");
  }
}
