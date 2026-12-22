/** 自动生成自后端权限、会话错误码和安全策略约束；运行 pnpm api:generate，禁止手改。 */
export const permissionCodes = [
  "read",
  "edit",
  "review",
  "publish",
  "execute",
  "data.read",
  "connections.manage",
  "identity.manage",
  "accounts.read",
  "accounts.manage",
  "roles.read",
  "roles.manage",
  "applications.read",
  "applications.manage",
  "security.read",
  "security.manage",
  "security.audit.read",
] as const;
export const consoleSessionErrors = {
  ACCESS_EXPIRED: "AUTH_TOKEN_EXPIRED",
  REAUTHENTICATION_FAILED: "REAUTHENTICATION_FAILED",
} as const;
export const securityPolicyLimits = {
  access_token_seconds: { minimum: 60, maximum: 3600, default: 3600 },
  refresh_token_seconds: { minimum: 300, maximum: 172800, default: 172800 },
  session_absolute_seconds: { minimum: 300, maximum: 172800, default: 172800 },
  reauth_seconds: { minimum: 30, maximum: 300, default: 300 },
  password_min_length: { minimum: 15, maximum: 256, default: 15 },
} as const;
