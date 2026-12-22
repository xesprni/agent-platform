/** 资源版本公开读取入口：目录仅元数据，正文按指定修订单独读取。 */
import { z } from "zod";
import { api, ApiDefaults } from "../../api/client";
import { jsonObject, listSchema } from "../../api/contracts";
import type { ResourceKind } from "./types";

export const assetVersionSchema = z.object({
  revision: z.number().int().positive(),
  digest: z.string(),
  created_at: z.string(),
});
export const assetVersionDetailSchema = assetVersionSchema.extend({
  asset_id: z.string(),
  config: jsonObject,
});
export type AssetVersion = z.infer<typeof assetVersionSchema>;
export const assetMetadataSchema = z.object({
  id: z.string(),
  name: z.string(),
  description: z.string().optional(),
  revision: z.number().int().positive(),
  enabled: z.boolean(),
});
export type AssetMetadata = z.infer<typeof assetMetadataSchema>;
export interface AssetVersionSelection {
  kind: ResourceKind;
  assetId: string;
  revision: number;
}
export const assetVersionsApi = {
  /** 名称与实时启停投影不携带正文；不会用当前修订替换已有绑定。 */
  metadata: ({
    kind,
    assetId,
    signal,
  }: Omit<AssetVersionSelection, "revision"> & { signal: AbortSignal }) =>
    api.request(
      `/${kind}/${encodeURIComponent(assetId)}?metadata_only=true`,
      assetMetadataSchema.refine(
        (value) => value.id === assetId,
        "资源信息响应与选择不一致",
      ),
      { signal },
    ),
  options: ({
    kind,
    assetId,
    page,
    pageSize = ApiDefaults.pageSize,
    signal,
  }: {
    kind: ResourceKind;
    assetId: string;
    page: number;
    pageSize?: number;
    signal: AbortSignal;
  }) =>
    api.request(
      `/${kind}/${encodeURIComponent(assetId)}/version-options?offset=${page * pageSize}&limit=${pageSize}`,
      listSchema(assetVersionSchema),
      { signal },
    ),
  detail: ({
    kind,
    assetId,
    revision,
    signal,
  }: AssetVersionSelection & { signal: AbortSignal }) =>
    api.request(
      `/${kind}/${encodeURIComponent(assetId)}/versions/${revision}`,
      assetVersionDetailSchema.refine(
        (value) => value.asset_id === assetId && value.revision === revision,
        "资源版本响应与选择不一致",
      ),
      { signal },
    ),
};
