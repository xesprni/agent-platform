/** 统一应用账号或匿名访客的外观，编辑器与业务路由共享同一个显示上下文。 */
import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useLayoutEffect,
  useState,
  type ReactNode,
} from "react";
import { applyPalette } from "./appearanceTokens";
import { useAccountTheme } from "./useAccountTheme";
import {
  ThemeDefaults,
  type Theme,
  type ResolvedTheme,
  type ThemeController,
} from "./preferences";

export type { Theme, ResolvedTheme } from "./preferences";
export class ThemeSettings {
  static readonly storageKey = "agent-platform:theme";
  static readonly mediaQuery = "(prefers-color-scheme: dark)";
}
interface ThemeContextValue extends ThemeController {
  theme: Theme;
  resolvedTheme: ResolvedTheme;
  systemTheme: ResolvedTheme;
  setTheme: (theme: Theme) => void;
}

function readGuestMode(): Theme {
  try {
    const mode = window.localStorage.getItem(ThemeSettings.storageKey);
    if (mode === "light" || mode === "dark") return mode;
  } catch {
    /* 受限存储下仍可显示登录页。 */
  }
  return "system";
}

function systemTheme(): ResolvedTheme {
  return typeof matchMedia === "function" &&
    matchMedia(ThemeSettings.mediaQuery).matches
    ? "dark"
    : "light";
}

const ThemeContext = createContext<ThemeContextValue>({
  preferences: ThemeDefaults.preferences,
  revision: 0,
  status: "ready",
  error: "",
  reload: () => undefined,
  savePreferences: async () => false,
  theme: "system",
  resolvedTheme: "light",
  systemTheme: "light",
  setTheme: () => undefined,
});

function ThemeDisplay({
  controller,
  children,
}: {
  controller: ThemeController;
  children: ReactNode;
}) {
  const [system, setSystem] = useState<ResolvedTheme>(systemTheme);
  const preferences = controller.preferences;
  const theme = preferences.mode;
  const resolvedTheme = theme === "system" ? system : theme;

  useEffect(() => {
    if (typeof matchMedia !== "function") return;
    const media = matchMedia(ThemeSettings.mediaQuery);
    const update = () => setSystem(media.matches ? "dark" : "light");
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);

  useLayoutEffect(() => {
    const root = document.documentElement;
    root.classList.toggle("dark", resolvedTheme === "dark");
    root.dataset.theme = resolvedTheme;
    root.dataset.palette = preferences.palette;
    root.dataset.fontSize = preferences.font_size;
    root.dataset.density = preferences.density;
    root.style.colorScheme = resolvedTheme;
    applyPalette(root, preferences.palette, resolvedTheme);
    const shellColor = getComputedStyle(root)
      .getPropertyValue("--sidebar-surface")
      .trim();
    if (shellColor)
      document
        .querySelector('meta[name="theme-color"]')
        ?.setAttribute("content", shellColor);
  }, [preferences, resolvedTheme]);

  const value = useMemo<ThemeContextValue>(
    () => ({
      ...controller,
      theme,
      resolvedTheme,
      systemTheme: system,
      setTheme: (mode) => {
        void controller.savePreferences({ ...preferences, mode });
      },
    }),
    [controller, theme, resolvedTheme, system, preferences],
  );
  return (
    <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>
  );
}

/** 匿名入口沿用本机的旧亮暗偏好，该值不会进入任何账号的设置。 */
export function ThemeProvider({ children }: { children: ReactNode }) {
  const [mode, setMode] = useState<Theme>(readGuestMode);
  useEffect(() => {
    const synchronize = (event: StorageEvent) => {
      if (event.key === null || event.key === ThemeSettings.storageKey)
        setMode(readGuestMode());
    };
    window.addEventListener("storage", synchronize);
    return () => window.removeEventListener("storage", synchronize);
  }, []);
  const controller = useMemo<ThemeController>(
    () => ({
      preferences: { ...ThemeDefaults.preferences, mode },
      revision: 0,
      status: "ready",
      error: "",
      reload: () => setMode(readGuestMode()),
      async savePreferences(next) {
        setMode(next.mode);
        try {
          window.localStorage.setItem(ThemeSettings.storageKey, next.mode);
        } catch {
          /* 匿名模式在当前页仍然有效。 */
        }
        return true;
      },
    }),
    [mode],
  );
  return <ThemeDisplay controller={controller}>{children}</ThemeDisplay>;
}

/** 按已验证的租户和用户标识挂载一次，路由与显示偏好变化均保留工作区实例。 */
export function AccountThemeProvider({
  accountKey,
  children,
}: {
  accountKey: string;
  children: ReactNode;
}) {
  const controller = useAccountTheme(accountKey);
  return <ThemeDisplay controller={controller}>{children}</ThemeDisplay>;
}

export function useTheme(): ThemeContextValue {
  return useContext(ThemeContext);
}
