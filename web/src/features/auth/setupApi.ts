/** 首次设置的匿名协议；状态可重读，创建请求不自动重放。 */
import { z } from "zod";
import { ApiRequestLimits, api } from "../../api/client";
import type { RequestBody } from "../../api/requests";
import { authRequest } from "./session";

const setupStatus = z.object({
  state: z.enum(["required", "pending", "complete"]),
  password_min_length: z.number().int().positive(),
});

export function readSetupStatus(signal?: AbortSignal) {
  return api.request("/auth/setup", setupStatus, { signal, anonymous: true });
}

export function createAdministrator(
  command: RequestBody<"/admin/riskcenter/auth/setup", "post">,
) {
  return authRequest(
    "/auth/setup",
    z.object({ completed: z.literal(true) }),
    command,
    "POST",
    { anonymous: true, timeoutMs: ApiRequestLimits.componentInitializationMs },
  );
}
