import type { DirectoryPageQuery } from "../resource-management/types";
/** 资产 API 统一 CAS；测试结果和版本列表来自服务端。 */
import { z } from "zod";
import type { components } from "../../api/generated/openapi";
import { api } from "../../api/client";
import { modelProviderCatalog } from "./modelProviders";
import { listSchema } from "../../api/contracts";
import {
  assetSchema,
  resourceCommand,
  type Asset,
  type ResourceDraft,
  type ResourceKind,
} from "./types";

const defaultMcpNameSchema = z
  .string()
  .trim()
  .transform((value) => value || undefined)
  .nullish();
export const resourceApi = {
  providers: (signal: AbortSignal) =>
    api.request("/model-providers", modelProviderCatalog, { signal }),
  probeModel: (id: string, model: string, signal: AbortSignal) =>
    api.request(
      `/model-connections/${encodeURIComponent(id)}/test`,
      z.object({
        status: z.literal("SUCCEEDED"),
        model_id: z.literal(model),
        latency_ms: z.number().nonnegative(),
      }),
      {
        method: "POST",
        body: {
          model_id: model,
        } satisfies components["schemas"]["ModelProbeCommand"],
        signal,
      },
    ),
  list: (kind: ResourceKind, query: DirectoryPageQuery, signal: AbortSignal) =>
    api.request(
      `/${kind}?offset=${query.page * query.pageSize}&limit=${query.pageSize}`,
      // 空白部署配置按未配置处理，避免生成一个不可读取的默认连接卡片。
      listSchema(assetSchema).extend({ default_mcp: defaultMcpNameSchema }),
      { signal },
    ),
  detail: (kind: ResourceKind, id: string, signal?: AbortSignal) =>
    api.request(
      `/${kind}/${encodeURIComponent(id)}`,
      assetSchema.refine(
        (value) => value.id === id,
        "资源响应与当前对象不一致",
      ),
      { signal },
    ),
  remove: (kind: ResourceKind, asset: Asset, reason: string) =>
    api.request(
      `/${kind}/${encodeURIComponent(asset.id)}`,
      assetSchema.refine(
        (value) => value.id === asset.id,
        "删除回执与资源不一致",
      ),
      {
        method: "DELETE",
        body: {
          expected_revision: asset.revision,
          reason,
        } satisfies components["schemas"]["DeleteAssetCommand"],
      },
    ),
  save: (options: {
    kind: ResourceKind;
    draft: ResourceDraft;
    asset?: Asset;
  }) =>
    api.request(
      `/${options.kind}${options.asset ? `/${encodeURIComponent(options.asset.id)}` : ""}`,
      assetSchema.refine(
        (value) => !options.asset || value.id === options.asset.id,
        "资源写入回执与当前对象不一致",
      ),
      {
        method: options.asset ? "PATCH" : "POST",
        body: resourceCommand(options),
      },
    ),
  setEnabled: (kind: ResourceKind, asset: Asset) =>
    api.request(
      `/${kind}/${encodeURIComponent(asset.id)}`,
      assetSchema.refine(
        (value) => value.id === asset.id,
        "资源启停回执与当前对象不一致",
      ),
      {
        method: "PATCH",
        body: { expected_revision: asset.revision, enabled: !asset.enabled },
      },
    ),
  versions: (kind: ResourceKind, id: string) =>
    api.request(`/${kind}/${encodeURIComponent(id)}/versions`, z.unknown()),
  test: (kind: ResourceKind, id: string, signal?: AbortSignal) =>
    api.request(`/${kind}/${encodeURIComponent(id)}/test`, z.unknown(), {
      method: "POST",
      signal,
    }),
  testModel: (id: string, signal: AbortSignal) =>
    api.request(
      `/model-connections/${encodeURIComponent(id)}/test`,
      z.unknown(),
      {
        method: "POST",
        signal,
      },
    ),
};
