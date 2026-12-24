/** 使用现有身份传输层。所有读取可中止，更新只单次提交。 */
import { z } from "zod";
import { api, responseError } from "../../api/client";
import type { components } from "../../api/generated/openapi";

type Schema = components["schemas"];
export const phaseLabels = {
  idle: "尚未开始",
  checking: "正在核验环境",
  pulling: "正在下载镜像",
  restarting: "正在重启服务",
  verifying: "正在检查服务健康",
  succeeded: "更新成功",
  rolled_back: "已恢复原版本",
  failed: "更新失败",
} satisfies Record<Schema["Phase"], string>;
const progress = z.object({
  generation: z.uuid(),
  phase: z.custom<Schema["Phase"]>(
    (value) => typeof value === "string" && Object.hasOwn(phaseLabels, value),
  ),
  target: z.string().nullish(),
  events: z.array(z.string()).default([]),
  manual_recovery: z.boolean().default(false),
}) satisfies z.ZodType<Schema["Progress"]>;

const status = z.object({
  current: z.string(),
  server_configured: z.boolean(),
  executor_configured: z.boolean(),
  progress: progress.nullable(),
}) satisfies z.ZodType<Schema["UpdateStatus"]>;
const check = status.extend({
  available: z.boolean(),
  release: z.object({
    version: z.string(),
    minimum_version: z.string(),
    image: z.string().regex(/@sha256:[a-f0-9]{64}$/),
    published: z.string(),
    changelog: z.string(),
    security_required: z.boolean(),
    schema_version: z.literal(1),
    expires_at: z.string(),
    database_backward_compatible: z.literal(true),
  }),
}) satisfies z.ZodType<Schema["UpdateCheck"]>;
const page = z.object({
  lines: z.array(z.string()),
  before: z.number().nullable(),
}) satisfies z.ZodType<Schema["LogPage"]>;
export type UpdateStatus = z.infer<typeof status>;
export type UpdateCheck = z.infer<typeof check>;
export function inProgress(value?: UpdateStatus["progress"]) {
  return (
    !!value &&
    ["checking", "pulling", "restarting", "verifying"].includes(value.phase)
  );
}
export const maintenance = {
  status: (signal: AbortSignal) =>
    api.request("/system/updates/status", status, { signal }),
  check: (signal: AbortSignal) =>
    api.request("/system/updates/check", check, { method: "POST", signal }),
  apply: (body: Schema["ApplyUpdate"], signal: AbortSignal) =>
    api.request("/system/updates/apply", progress, {
      method: "POST",
      body,
      signal,
    }),
  files: (signal: AbortSignal) =>
    api.request("/diagnostics/logs", z.array(z.string()), { signal }),
  lines: (params: URLSearchParams, signal: AbortSignal) =>
    api.request(`/diagnostics/logs/search?${params}`, page, { signal }),
  async download(file: string, signal: AbortSignal) {
    const response = await api.authenticatedFetch(
      `/diagnostics/logs/download?${new URLSearchParams({ file })}`,
      { signal: AbortSignal.any([signal, AbortSignal.timeout(120000)]) },
    );
    if (!response.ok)
      throw responseError(
        response.status,
        await response.json().catch(() => null),
      );
    const blob = await response.blob();
    if (signal.aborted) return;
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = file;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  },
};
