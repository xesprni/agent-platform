/** 人工认证输入从实际端点派生，响应由contracts继续校验。 */
import type { RequestBody } from "../../api/requests";
export type LoginRequest = RequestBody<"/admin/platform/auth/login", "post">;
export type VerifyMfaRequest = RequestBody<"/admin/platform/auth/mfa/verify", "post">;
export type EnrollmentRequest = RequestBody<"/admin/platform/auth/mfa/enroll", "post">;
export type ConfirmEnrollmentRequest = RequestBody<
  "/admin/platform/auth/mfa/confirm",
  "post"
>;
export type DisableMfaRequest = RequestBody<"/admin/platform/auth/mfa/disable", "post">;
export type ChangePasswordRequest = RequestBody<"/admin/platform/auth/password", "put">;
export type SetPasswordRequest = RequestBody<"/admin/platform/auth/activate", "post">;

export type RecoverMfaRequest = RequestBody<"/admin/platform/auth/mfa/recover", "post">;
