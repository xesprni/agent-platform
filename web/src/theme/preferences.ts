/** 主题设置使用服务端同源预设，读取时校验完整快照后再应用到页面。 */
import { z } from "zod";
import type { components } from "../api/generated/openapi";
import {
  defaultThemePreferences,
  themeOptions,
} from "../api/generated/themePreferences";

export type ThemePreferences = components["schemas"]["ThemePreferences"];
export type UserThemeView = components["schemas"]["UserThemeView"];
export type Theme = ThemePreferences["mode"];
export type Palette = ThemePreferences["palette"];
export type ResolvedTheme = Exclude<Theme, "system">;

export class ThemeDefaults {
  static readonly preferences: ThemePreferences = defaultThemePreferences;
}

export const userThemeSchema: z.ZodType<UserThemeView> = z.object({
  revision: z.number().int().nonnegative(),
  preferences: z.object({
    mode: z.enum(themeOptions.mode),
    palette: z.enum(themeOptions.palette),
    font_size: z.enum(themeOptions.font_size),
    layout: z.enum(themeOptions.layout),
    density: z.enum(themeOptions.density),
  }),
});

export type ThemeStatus = "loading" | "ready" | "saving" | "error" | "conflict";

export interface ThemeController {
  revision: number;
  preferences: ThemePreferences;
  status: ThemeStatus;
  error: string;
  savePreferences: (
    value: ThemePreferences,
    expectedRevision?: number,
  ) => Promise<boolean>;
  reload: () => void;
}
