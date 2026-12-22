/** 组织安全策略与已脱敏事件公开契约；认证模式由部署决定。 */
import { z } from "zod";
import { securityPolicyLimits } from "../../api/generated/accessDefaults";
export class SecurityLimits {
  static readonly minRefreshSeconds =
    securityPolicyLimits.refresh_token_seconds.minimum;
  static readonly maxRefreshSeconds =
    securityPolicyLimits.refresh_token_seconds.maximum;
  static readonly minAccessSeconds =
    securityPolicyLimits.access_token_seconds.minimum;
  static readonly maxAccessSeconds =
    securityPolicyLimits.access_token_seconds.maximum;
  static readonly minSessionSeconds =
    securityPolicyLimits.session_absolute_seconds.minimum;
  static readonly maxSessionSeconds =
    securityPolicyLimits.session_absolute_seconds.maximum;
  static readonly minReauthSeconds =
    securityPolicyLimits.reauth_seconds.minimum;
  static readonly maxReauthSeconds =
    securityPolicyLimits.reauth_seconds.maximum;
  static readonly minPasswordLength =
    securityPolicyLimits.password_min_length.minimum;
  static readonly maxPasswordLength =
    securityPolicyLimits.password_min_length.maximum;
}
export const policySchema = z.object({
  revision: z.number().int(),
  access_token_seconds: z.number().int(),
  refresh_token_seconds: z.number().int(),
  session_absolute_seconds: z.number().int(),
  reauth_seconds: z.number().int(),
  password_min_length: z.number().int(),
  mfa_mode: z.enum(["required", "local_password"]),
});
export type SecurityPolicy = z.infer<typeof policySchema>;
export const eventSchema = z.object({
  id: z.string(),
  actor_id: z.string().nullable(),
  actor_name: z.string().nullable(),
  application_id: z.string().nullable(),
  action: z.string(),
  resource_id: z.string().nullable(),
  outcome: z.string(),
  created_at: z.string(),
  trace_id: z.string().nullable(),
  payload: z.record(z.string(), z.unknown()),
});
