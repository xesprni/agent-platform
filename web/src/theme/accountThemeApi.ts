/** 本人主题接口由当前会话鉴权，写入固定最后一次读取的修订。 */
import { api } from "../api/client";
import type { components } from "../api/generated/openapi";
import { userThemeSchema, type UserThemeView } from "./preferences";

class AccountThemeApi {
  static readonly path = "/auth/me/theme";
}

export function readAccountTheme(signal: AbortSignal): Promise<UserThemeView> {
  return api.request(AccountThemeApi.path, userThemeSchema, { signal });
}

export function writeAccountTheme(
  body: components["schemas"]["SaveUserTheme"],
  signal: AbortSignal,
): Promise<UserThemeView> {
  return api.request(AccountThemeApi.path, userThemeSchema, {
    method: "PUT",
    body,
    signal,
  });
}
