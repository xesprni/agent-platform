/** 外部应用管理协议；凭据目录不包含secret，历史授权字段仅用于兼容读取。 */
import { z } from "zod";
export const grantSchema = z.object({
  policy_id: z.string(),
  policy_name: z.string(),
  can_execute: z.boolean(),
  can_read: z.boolean(),
  allowed_output_paths: z.array(z.string()),
});
export type Grant = z.infer<typeof grantSchema>;
export const budgetSchema = z.object({
  requests_per_minute: z.number().int().positive(),
  burst: z.number().int().positive(),
  max_concurrent: z.number().int().positive(),
  max_body_bytes: z.number().int().positive(),
  max_result_bytes: z.number().int().positive(),
  token_requests_per_minute: z.number().int().positive(),
  deadline_seconds: z.number().int().positive(),
});
export const credentialSchema = z.object({
  id: z.string(),
  name: z.string(),
  fingerprint: z.string(),
  enabled: z.boolean(),
  created_at: z.string(),
  expires_at: z.string().nullable(),
  revoked_at: z.string().nullable(),
  last_used_at: z.string().nullable(),
});
export const applicationSchema = z.object({
  id: z.string(),
  name: z.string(),
  description: z.string().nullable(),
  owner_id: z.string().nullable(),
  owner_name: z.string().nullable(),
  enabled: z.boolean(),
  service_identity_id: z.string(),
  revision: z.number().int(),
  authz_revision: z.number().int(),
  scopes: z.array(z.string()),
  grants: z.array(grantSchema),
  budgets: budgetSchema,
  credentials: z.array(credentialSchema),
  credential_total: z.number().int().nonnegative(),
  created_at: z.string(),
  last_used_at: z.string().nullable(),
});
export type Application = z.infer<typeof applicationSchema>;
export const credentialIssuedSchema = z.object({
  credential: credentialSchema,
  client_id: z.string(),
  client_secret: z.string(),
  expires_at: z.string().nullable(),
});
