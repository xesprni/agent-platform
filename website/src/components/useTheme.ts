/** 首绘偏好由 index.html 提供，之后只有本 Hook 修改根节点。存储失败不影响当前页面。 */
import { useEffect, useLayoutEffect, useState } from "react";

export type Theme = "light" | "dark";
export type Preference = Theme | "system";
interface ThemeState {
  mode: Preference;
  theme: Theme;
  select: (value: Preference) => void;
}
const storageKey = "jianhao-theme";
const systemTheme = "(prefers-color-scheme: dark)";
function preference(value: string | null | undefined): Preference {
  return value === "dark" || value === "light" ? value : "system";
}
function systemColor(): Theme {
  return matchMedia(systemTheme).matches ? "dark" : "light";
}
/** 显式选择时不订阅系统变化，回到跟随模式时重新读取当前值。 */
export function useTheme(): ThemeState {
  const [mode, setMode] = useState(() =>
    preference(document.documentElement.dataset.mode),
  );
  const [system, setSystem] = useState<Theme>(systemColor);
  const theme = mode === "system" ? system : mode;
  useLayoutEffect(() => {
    const root = document.documentElement;
    root.dataset.theme = theme;
    root.dataset.mode = mode;
    root.style.colorScheme = theme;
  }, [theme, mode]);
  useLayoutEffect(() => {
    if (mode !== "system") return;
    const query = matchMedia(systemTheme);
    const sync = (): void => setSystem(systemColor());
    query.addEventListener("change", sync);
    sync();
    return () => query.removeEventListener("change", sync);
  }, [mode]);
  useEffect(() => {
    const sync = (event: StorageEvent): void => {
      if (event.key === storageKey || event.key === null) {
        setSystem(systemColor());
        setMode(preference(event.newValue));
      }
    };
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, []);
  function select(value: Preference): void {
    setSystem(systemColor());
    setMode(value);
    try {
      localStorage.setItem(storageKey, value);
    } catch {
      // file 协议和隐私模式可能拒绝写入，此时保留内存中的选择。
    }
  }
  return { mode, theme, select };
}
