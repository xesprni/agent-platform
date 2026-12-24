/** 复用管理台认证和 OpenAPI 类型。升级只消费有界 NDJSON，断流不重发。 */
import { z } from "zod";
import {
  api,
  ApiError,
  ResponseContractError,
  responseError,
} from "../../api/client";
import { cliConstraints } from "../../api/generated/cliConstraints";
import type { components } from "../../api/generated/openapi";

type Schema = components["schemas"];
export type Preset = Schema["CliPreset"];
export type Connection = Schema["CliConnection"];
export type Health = Schema["CliHealth"];
export type Receipt = Schema["CliReceipt"];
export type Check = Schema["CliCheck"];
export type Login = Schema["LoginView"];
export type LoginRequest = Schema["LoginRequest"];
export type AuthMode = Schema["AuthMode"];
export type Connect = Schema["CliConnect"];

class CliLimits {
  static readonly logins = "/agent-cli/logins";
  static readonly root = "/agent-cli/connections";
  static readonly timeoutMs = 150000;
  static readonly cancelTimeoutMs = 8000;
  static readonly streamBytes = 32768;
}

const cli = z.enum(cliConstraints.ids);
const health = z.object({
  state: z.enum(cliConstraints.states),
  guidance: z.string(),
}) satisfies z.ZodType<Health>;
export const presetSchema = health
  .extend({
    cli,
    name: z.string(),
    executable: z.string(),
    model_id: z.string().nullable(),
    credential: z.string().nullable(),
    region: z.enum(cliConstraints.regions),
    supported_versions: z.array(z.string()),
    verification_url: z.enum(cliConstraints.verificationUrls).nullable(),
    device_model: z.string().nullable(),
    connectable: z.boolean(),
    auth_modes: z.array(z.enum(cliConstraints.modes)),
    login_hint: z.string(),
    device_available: z.boolean(),
    model_hint: z.string().nullish(),
    version: z.string().nullable(),
  })
  .refine(
    (item) =>
      item.verification_url === cliConstraints.verificationUrlsByCli[item.cli],
  ) satisfies z.ZodType<Preset>;
const connection = z.object({
  cli,
  id: z.string().min(1),
  name: z.string(),
  version: z.string(),
  model_id: z.string(),
  revision: z.number().int().positive(),
  enabled: z.boolean(),
  auth_mode: z.enum(cliConstraints.modes),
  device_available: z.boolean(),
}) satisfies z.ZodType<Connection>;
export const loginView = z
  .strictObject({
    login_id: z.string().regex(/^[a-f0-9]{32}$/),
    phase: z.enum(cliConstraints.phases),
    guidance: z.string(),
    remaining_seconds: z.number().int().min(0).max(600),
    verification_url: z.enum(cliConstraints.verificationUrls).nullish(),
    user_code: z
      .string()
      .regex(new RegExp(cliConstraints.codePattern))
      .nullish(),
  })
  .refine((view) =>
    view.phase === "waiting"
      ? Boolean(view.user_code && view.verification_url)
      : !view.user_code && !view.verification_url,
  ) satisfies z.ZodType<Login>;
const receipt = health.extend({
  connection,
  profile_id: z.string().nullable(),
  logs: z.array(z.string()),
}) satisfies z.ZodType<Receipt>;
const check = health.extend({
  target_version: z.string().nullable(),
  update_available: z.boolean(),
}) satisfies z.ZodType<Check>;
const progress = z.object({
  message: z.string(),
  receipt: receipt.nullish(),
  error_code: z.string().nullish(),
  status: z.number().int().min(400).max(599).nullish(),
}) satisfies z.ZodType<Schema["CliProgress"]>;

function endpoint(item: Connection, action: string) {
  return `${CliLimits.root}/${encodeURIComponent(item.id)}/${action}`;
}
const post = (
  body: Schema["CliRevision"] | Connect | Schema["CliToggle"],
  signal: AbortSignal,
) => ({
  method: "POST" as const,
  body,
  signal,
  timeoutMs: CliLimits.timeoutMs,
});

interface UpgradeOptions {
  item: Connection;
  target: string;
  signal: AbortSignal;
  onProgress: (message: string) => void;
}

async function upgrade({
  item,
  target,
  signal,
  onProgress,
}: UpgradeOptions): Promise<Receipt> {
  const response = await api.authenticatedFetch(endpoint(item, "upgrade"), {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/x-ndjson",
    },
    body: JSON.stringify({
      expected_revision: item.revision,
      target_version: target,
    } satisfies Schema["CliUpgrade"]),
    signal: AbortSignal.any([signal, AbortSignal.timeout(CliLimits.timeoutMs)]),
  });
  if (!response.ok)
    throw responseError(
      response.status,
      await response.json().catch(() => null),
    );
  if (!response.body) throw new ResponseContractError();
  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8", { fatal: true });
  let buffer = "",
    total = 0;
  function consumeLine(line: string): Receipt | undefined {
    if (!line.trim()) return;
    let event: Schema["CliProgress"];
    try {
      event = progress.parse(JSON.parse(line));
    } catch {
      throw new ResponseContractError();
    }
    if (event.error_code)
      throw new ApiError(event.status ?? 500, event.error_code, event.message);
    if (!event.receipt) {
      onProgress(event.message);
      return;
    }
    const saved = event.receipt.connection;
    if (
      saved.id !== item.id ||
      saved.version !== target ||
      saved.revision !== item.revision + 1
    )
      throw new ResponseContractError();
    return event.receipt;
  }
  try {
    while (true) {
      const { done, value } = await reader.read();
      total += value?.byteLength ?? 0;
      if (total > CliLimits.streamBytes) throw new ResponseContractError();
      try {
        buffer += done
          ? decoder.decode()
          : decoder.decode(value, { stream: true });
      } catch {
        throw new ResponseContractError();
      }
      const lines = buffer.split("\n");
      buffer = done ? "" : (lines.pop() ?? "");
      for (const line of lines) {
        const result = consumeLine(line);
        if (result) return result;
      }
      if (done) throw new ResponseContractError();
    }
  } finally {
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}

function loginPath(id: string) {
  return `${CliLimits.logins}/${encodeURIComponent(id)}`;
}

export const cliApi = {
  begin: (body: LoginRequest) =>
    api.request(CliLimits.logins, loginView, { method: "POST", body }),
  poll: (id: string, signal: AbortSignal) =>
    api.request(loginPath(id), loginView, { signal }),
  cancel: (id: string) =>
    api.request(loginPath(id), z.null(), {
      method: "DELETE",
      timeoutMs: CliLimits.cancelTimeoutMs,
    }),
  finish: (id: string, signal: AbortSignal) =>
    api.request(`${loginPath(id)}/finish`, receipt, { method: "POST", signal }),
  rotate: (item: Connection, api_key: string, signal: AbortSignal) =>
    api.request(endpoint(item, "api-key"), receipt, {
      method: "POST",
      body: {
        api_key,
        expected_revision: item.revision,
      } satisfies Schema["CliRotateKey"],
      signal,
      timeoutMs: CliLimits.timeoutMs,
    }),
  presets: (signal: AbortSignal) =>
    api.request("/agent-cli/presets", z.array(presetSchema), {
      signal,
      timeoutMs: CliLimits.timeoutMs,
    }),
  connections: (offset: number, limit: number, signal: AbortSignal) =>
    api.request(
      `${CliLimits.root}?offset=${offset}&limit=${limit}`,
      z.object({
        items: z.array(connection),
        total: z.number().int().nonnegative(),
      }) satisfies z.ZodType<Schema["CliPage"]>,
      { signal },
    ),
  connect: (command: Connect, signal: AbortSignal) =>
    api.request(CliLimits.root, receipt, post(command, signal)),
  verify: (item: Connection, signal: AbortSignal) =>
    api.request(
      endpoint(item, "verify"),
      health,
      post({ expected_revision: item.revision }, signal),
    ),
  check: (item: Connection, signal: AbortSignal) =>
    api.request(
      endpoint(item, "check"),
      check,
      post({ expected_revision: item.revision }, signal),
    ),
  revoke: (item: Connection, signal: AbortSignal) =>
    api.request(
      endpoint(item, "enabled"),
      connection,
      post(
        {
          expected_revision: item.revision,
          enabled: false,
          emergency_revoke: true,
        } satisfies Schema["CliToggle"],
        signal,
      ),
    ),
  toggle: (item: Connection, signal: AbortSignal) =>
    api.request(
      endpoint(item, "enabled"),
      connection,
      post(
        { expected_revision: item.revision, enabled: !item.enabled },
        signal,
      ),
    ),
  upgrade,
};
