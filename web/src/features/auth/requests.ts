/** 人工认证输入从实际端点派生，响应由contracts继续校验。 */
import type { RequestBody } from "../../api/requests";
export type LoginRequest = RequestBody<"/admin/riskcenter/auth/login", "post">;
export type VerifyMfaRequest = RequestBody<"/admin/riskcenter/auth/mfa/verify", "post">;
export type EnrollmentRequest = RequestBody<"/admin/riskcenter/auth/mfa/enroll", "post">;
export type ConfirmEnrollmentRequest = RequestBody<
  "/admin/riskcenter/auth/mfa/confirm",
  "post"
>;
export type DisableMfaRequest = RequestBody<"/admin/riskcenter/auth/mfa/disable", "post">;
export type ChangePasswordRequest = RequestBody<"/admin/riskcenter/auth/password", "put">;
export type SetPasswordRequest = RequestBody<"/admin/riskcenter/auth/activate", "post">;

export type RecoverMfaRequest = RequestBody<"/admin/riskcenter/auth/mfa/recover", "post">;
