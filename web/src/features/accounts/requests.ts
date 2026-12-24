/** 管理写DTO直接使用生成协议；响应继续由本模块Zod边界校验。 */
import type { RequestBody } from "../../api/requests";
export type CreateAccountRequest = RequestBody<"/admin/platform/accounts", "post">;
export type UpdateAccountRequest = RequestBody<
  "/admin/platform/accounts/{account_id}",
  "patch"
>;
export type AccountActionRequest = RequestBody<
  "/admin/platform/accounts/{account_id}/disable",
  "post"
>;
export type ResetAccountRequest = RequestBody<
  "/admin/platform/accounts/{account_id}/reset-password",
  "post"
>;

export type RecoverAccountMfaRequest = RequestBody<
  "/admin/platform/accounts/{account_id}/recover-mfa",
  "post"
>;
