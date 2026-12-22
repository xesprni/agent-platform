/** 人工账户公开协议，不包含密码、内部键或可重复读取的激活凭证。 */
import { z } from "zod";
export const roleSummarySchema = z.object({
  id: z.string(),
  code: z.string(),
  name: z.string(),
  enabled: z.boolean(),
});
export const accountSchema = z.object({
  id: z.string(),
  username: z.string(),
  display_name: z.string(),
  kind: z.string(),
  is_admin: z.boolean(),
  enabled: z.boolean(),
  credential_state: z.string(),
  revision: z.number().int(),
  roles: z.array(roleSummarySchema),
  permissions: z.array(z.string()),
  mfa_enabled: z.boolean(),
  created_at: z.string(),
  last_login_at: z.string().nullable(),
});
export type Account = z.infer<typeof accountSchema>;
export const accountCreatedSchema = z.object({
  account: accountSchema,
  activation_token: z.string(),
  expires_at: z.string(),
});
export const accountResetSchema = z.object({
  reset_token: z.string(),
  expires_at: z.string(),
});

export const accountMfaRecoverySchema = z.object({
  recovery_token: z.string(),
  expires_at: z.string(),
});
