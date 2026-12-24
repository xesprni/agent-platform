/** CLI 适配器、状态和接入约束由 OpenAPI 生成，使用 api:generate 更新。 */
export const cliConstraints = {
  ids: ["claude", "codex", "gemini", "opencode", "cursor", "aider"],
  modes: ["api_key", "device_code"],
  phases: ["starting", "waiting", "verifying", "ready", "failed"],
  verificationUrl: "https://auth.openai.com/codex/device",
  codePattern: "^[A-Z0-9]{4}-[A-Z0-9]{4}$",
  states: [
    "unknown",
    "installed",
    "missing",
    "unauthenticated",
    "error",
    "available",
    "disabled",
  ],
  modelPattern: "^[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}$",
  modelLength: 96,
  nameLength: 120,
  keyLength: 4096,
} as const;
