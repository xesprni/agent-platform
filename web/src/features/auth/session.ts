/** cookie 会话协调：同标签 single-flight，跨标签 Web Locks 串行轮换，不传播秘密。 */
import { z } from "zod";
import {
  ApiDefaults,
  ApiError,
  api,
  type RequestOptions,
} from "../../api/client";
import { completeSchema, type LoginComplete } from "./contracts";
let csrfToken = "";
let refreshFlight: Promise<LoginComplete> | undefined;
let epoch = 0;
const channel =
  typeof BroadcastChannel === "undefined"
    ? null
    : new BroadcastChannel("agent-platform.session-state");
export function onSessionNotice(listener: () => void): () => void {
  const receive = (event: MessageEvent<unknown>) => {
    if (event.data === "refreshed") csrfToken = "";
    if (event.data === "signed-out") listener();
  };
  channel?.addEventListener("message", receive);
  return () => channel?.removeEventListener("message", receive);
}
export function resetSession(broadcast = false): void {
  epoch += 1;
  csrfToken = "";
  api.setToken(null);
  if (broadcast) channel?.postMessage("signed-out");
}
export function acceptSession(
  value: LoginComplete,
  preserveIdentity = false,
): void {
  if (!preserveIdentity) epoch += 1;
  api.setToken(value.access_token, preserveIdentity);
  csrfToken = value.csrf_token ?? "";
}
export async function csrf(forRefresh = false): Promise<string> {
  if (csrfToken) return csrfToken;
  const started = epoch;
  const value = await api.request(
    "/auth/csrf",
    z.object({
      csrf_token: z.string(),
      has_refresh_cookie: z.boolean().optional(),
    }),
    { anonymous: true },
  );
  if (started !== epoch) throw new DOMException("身份已变化", "AbortError");
  // 旧后端没有提示字段，继续走原有轮换流程。新访客没有 Cookie 时无需发送无效请求。
  if (forRefresh && value.has_refresh_cookie === false)
    throw new ApiError(401, "UNAUTHENTICATED", "请登录管理台");
  csrfToken = value.csrf_token;
  return csrfToken;
}
async function sendAuthRequest<T>(
  path: string,
  schema: z.ZodType<T, unknown>,
  options: Pick<RequestOptions, "anonymous" | "body" | "method" | "timeoutMs">,
  expectedEpoch: number,
): Promise<T> {
  if (expectedEpoch !== epoch)
    throw new DOMException("身份已变化", "AbortError");
  // 同一个锁内重读当前cookie绑定值，不能依赖另一标签页刷新前缓存的CSRF。
  csrfToken = "";
  const token = await csrf(path === "/auth/refresh");
  if (expectedEpoch !== epoch)
    throw new DOMException("身份已变化", "AbortError");
  return api.request(path, schema, {
    ...options,
    csrfToken: token,
  });
}
async function withSessionLock<T>(action: () => Promise<T>): Promise<T> {
  if (!navigator.locks)
    throw new Error(
      "浏览器不支持安全多标签会话，请使用支持 Web Locks 的浏览器。",
    );
  return await navigator.locks.request(
    "agent-platform.refresh",
    { signal: AbortSignal.timeout(ApiDefaults.timeoutMs) },
    action,
  );
}
export async function authRequest<T>(
  path: string,
  schema: z.ZodType<T, unknown>,
  body?: unknown,
  method: "POST" | "PUT" | "DELETE" = "POST",
  options: Pick<RequestOptions, "anonymous" | "timeoutMs"> = {},
): Promise<T> {
  const started = epoch;
  return withSessionLock(() =>
    sendAuthRequest(path, schema, { ...options, body, method }, started),
  );
}
export function announceSessionChange(): void {
  channel?.postMessage("signed-out");
}
export function refreshSession(): Promise<LoginComplete> {
  if (refreshFlight) return refreshFlight;
  const started = epoch;
  const rotate = async () => {
    if (started !== epoch) throw new DOMException("会话已变化", "AbortError");
    // 其他标签可能已轮换，必须重新取得绑定当前cookie的CSRF值。
    csrfToken = "";
    const value = await sendAuthRequest(
      "/auth/refresh",
      completeSchema,
      { method: "POST", anonymous: true },
      started,
    );
    if (started !== epoch) throw new DOMException("会话已变化", "AbortError");
    acceptSession(value, true);
    channel?.postMessage("refreshed");
    return value;
  };
  const run = async (): Promise<LoginComplete> => {
    return withSessionLock(rotate);
  };
  const pending = run().finally(() => {
    refreshFlight = undefined;
  });
  refreshFlight = pending;
  return pending;
}
