/** 人工认证协议；挑战、一次性秘密和 access 均只在内存存在。 */
import { z } from "zod";
import { userSchema } from "../../api/contracts";
export const completeSchema = z.object({
  access_token: z.string().min(1),
  token_type: z.string(),
  user: userSchema.extend({ mfa_enabled: z.boolean() }),
  expires_in: z.number().positive(),
  session_expires_at: z.string().datetime({ offset: true }),
  csrf_token: z.string().nullable().optional(),
  recovery_codes: z.array(z.string()).nullable().optional(),
});
export const challengeSchema = z.object({
  next_step: z.literal("mfa"),
  challenge_token: z.string(),
  expires_at: z.string().datetime({ offset: true }),
});
export const loginResultSchema = z.union([completeSchema, challengeSchema]);
export type LoginComplete = z.infer<typeof completeSchema>;
export type LoginChallenge = z.infer<typeof challengeSchema>;
export const completedSchema = z.object({ completed: z.literal(true) });
export interface FactorInput {
  code?: string;
  recovery_code?: string;
}
export const enrollmentSchema = z.object({
  enrollment_id: z.string(),
  secret: z.string(),
  otpauth_uri: z.string(),
  expires_at: z.string().datetime({ offset: true }),
});
export const recoverySchema = completeSchema.extend({
  recovery_codes: z.array(z.string()),
});
export const sessionSchema = z.object({
  id: z.string(),
  created_at: z.string(),
  last_seen_at: z.string().nullable(),
  expires_at: z.string().datetime({ offset: true }),
  is_current: z.boolean(),
  user_agent: z.string().nullable(),
  ip: z.string().nullable(),
  revoked_at: z.string().nullable(),
});
