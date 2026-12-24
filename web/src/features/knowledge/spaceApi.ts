/** OpenViking 只通过已认证管理接口访问，凭据、临时上传标识不进入浏览器。 */
import { z } from "zod";
import { agentToolLimits } from "../../api/generated/agentToolLimits";
import { api, ApiDefaults } from "../../api/client";
import type { components } from "../../api/generated/openapi";

type Model = components["schemas"];
export type Layer = Model["Layer"];
export type SearchMode = NonNullable<Model["Find"]["mode"]>;
export type Hit = Model["Hit"];
export type Space = Model["Space"];
export class SpaceLimits {
  static readonly page = ApiDefaults.pageSize;
  static readonly bytes = 256 * 1024;
  static readonly uploadMs = 130000;
  static readonly bindings = agentToolLimits.maxKnowledgeBases;
  static readonly segmentBytes = 200;
}

const endpoint = "/knowledge-bases/spaces";
const path = (id: string) => endpoint + "/" + encodeURIComponent(id);
const layer = z.enum(["L0", "L1", "L2"]);
const space = z.object({
  id: z.string(),
  name: z.string(),
  root: z.string(),
  enabled: z.boolean(),
  description: z.string(),
  revision: z.number(),
  cleanup_state: z.enum(["pending", "failed", "cleaned"]).nullish(),
}) satisfies z.ZodType<Space>;
const listing = z.object({
  items: z.array(
    z.object({ uri: z.string(), directory: z.boolean(), abstract: z.string() }),
  ),
  has_more: z.boolean(),
}) satisfies z.ZodType<Model["Listing"]>;
const preview = z.object({
  uri: z.string(),
  source_uri: z.string(),
  layer,
  text: z.string(),
  state: z.enum(["available", "missing", "directory"]),
}) satisfies z.ZodType<Model["Preview"]>;
const hit = z.object({
  uri: z.string(),
  score: z.number().nullable(),
  abstract: z.string(),
  overview: z.string(),
  snippet: z.string(),
  layer: layer.nullable(),
}) satisfies z.ZodType<Hit>;
const imported = z.object({
  uri: z.string(),
  state: z.enum(["indexed", "pending", "failed"]),
}) satisfies z.ZodType<Model["Imported"]>;
const health = z.object({
  status: z.enum(["unconfigured", "ready", "unavailable"]),
  message: z.string(),
}) satisfies z.ZodType<Model["Health"]>;
export const spaceApi = {
  health: (signal: AbortSignal) =>
    api.request(endpoint + "/health", health, { signal }),
  spaces: (page: number, signal: AbortSignal, includeCleanup = false) =>
    api.request(
      endpoint +
        "?limit=" +
        SpaceLimits.page +
        "&offset=" +
        page * SpaceLimits.page +
        (includeCleanup ? "&include_cleanup=true" : ""),
      z.object({ items: z.array(space), total: z.number() }),
      { signal },
    ),
  create: (name: string, description: string) =>
    api.request(endpoint, space, {
      method: "POST",
      body: { name, description },
    }),
  remove: (current: Space) =>
    api.request(path(current.id), space, {
      method: "DELETE",
      timeoutMs: SpaceLimits.uploadMs,
      body: { expected_revision: current.revision },
    }),
  cleanup: (current: Space) =>
    api.request(path(current.id) + "/cleanup", space, {
      method: "POST",
      timeoutMs: SpaceLimits.uploadMs,
    }),
  toggle: (current: Space) =>
    api.request(path(current.id), space, {
      method: "PATCH",
      body: { expected_revision: current.revision, enabled: !current.enabled },
    }),
  browse: (id: string, body: Model["Browse"], signal: AbortSignal) =>
    api.request(path(id) + "/browse", listing, {
      method: "POST",
      body,
      signal,
    }),
  preview: (id: string, body: Model["ReadLayer"], signal: AbortSignal) =>
    api.request(path(id) + "/content", preview, {
      method: "POST",
      body,
      signal,
    }),
  search: (id: string, body: Model["Find"], signal: AbortSignal) =>
    api.request(path(id) + "/search", z.array(hit), {
      method: "POST",
      body,
      signal,
    }),
  upload: (id: string, body: Model["Document"]) =>
    api.request(path(id) + "/documents", imported, {
      method: "POST",
      body,
      timeoutMs: SpaceLimits.uploadMs,
    }),
  deleteEntry: (id: string, uri: string) =>
    api.request(path(id) + "/documents", z.null(), {
      method: "DELETE",
      timeoutMs: SpaceLimits.uploadMs,
      body: { path: uri },
    }),
};
export const labelOf = (space: Space, uri: string) =>
  space.root === uri ? space.name : uri.slice(uri.lastIndexOf("/") + 1);
