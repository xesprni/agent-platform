/** 有界策略工作区偏好；只存公开编号与视图，不保存权限、正文或凭据。 */
import { z } from "zod";
import { PolicyWorkspaceNavigation } from "./workspaceNavigation";

class WorkspacePreferenceLimits {
  static readonly key = "agent-platform.policy-assistant";
  static readonly maxEntries = 50;
  static readonly maxCharacters = 65536;
  static readonly maxScopeCharacters = 512;
  static readonly maxIdentifierCharacters = 36;
}
const preferenceSchema = z.object({
  scope: z.string().max(WorkspacePreferenceLimits.maxScopeCharacters),
  profileId: z
    .string()
    .min(1)
    .max(WorkspacePreferenceLimits.maxIdentifierCharacters)
    .optional(),
  view: z
    .string()
    .refine((value) =>
      PolicyWorkspaceNavigation.views.some((item) => item.value === value),
    )
    .optional(),
});
const preferencesSchema = z
  .array(preferenceSchema)
  .max(WorkspacePreferenceLimits.maxEntries);
type WorkspacePreference = Omit<z.infer<typeof preferenceSchema>, "scope">;

/** 视图是偏好，Agent编号只是恢复线索；真正资格由协作目录重新核验。 */
export class PolicyWorkspacePreferences {
  static scope(
    user: { tenant_id: string; id: string } | null | undefined,
    policyId: string,
  ): string {
    return user ? JSON.stringify([user.tenant_id, user.id, policyId]) : "";
  }

  static read(scope: string): WorkspacePreference {
    return scope
      ? (this.entries().find((entry) => entry.scope === scope) ?? {})
      : {};
  }

  /** 同作用域字段合并，最多保留最近50个工作区，存储受限时不阻塞当前页面。 */
  static remember(scope: string, preference: WorkspacePreference): void {
    if (!scope) return;
    const entries = this.entries();
    const current = entries.find((entry) => entry.scope === scope);
    const next = entries.filter((entry) => entry.scope !== scope);
    const parsed = preferenceSchema.safeParse({ ...current, ...preference, scope });
    if (!parsed.success) return;
    next.push(parsed.data);
    try {
      const serialized = JSON.stringify(
        next.slice(-WorkspacePreferenceLimits.maxEntries),
      );
      // URL作用域与JSON转义都可能放大写入，不能只在下次读取时才拒绝超限。
      if (serialized.length > WorkspacePreferenceLimits.maxCharacters) return;
      window.localStorage.setItem(
        WorkspacePreferenceLimits.key,
        serialized,
      );
    } catch {
      /* 存储不可用时仍保留组件内的选择和URL导航。 */
    }
  }

  private static entries(): z.infer<typeof preferencesSchema> {
    try {
      const raw = window.localStorage.getItem(WorkspacePreferenceLimits.key);
      if (!raw || raw.length > WorkspacePreferenceLimits.maxCharacters)
        return [];
      const result = preferencesSchema.safeParse(JSON.parse(raw));
      return result.success ? result.data : [];
    } catch {
      return [];
    }
  }
}
