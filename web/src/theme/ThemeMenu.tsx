/** 单次点击循环显示偏好；沿用原文件名以保持应用壳层的导入兼容。 */
import { Moon, Sun, Monitor, type LucideIcon } from "lucide-react";
import { IconButton } from "../components/Button";
import { useTheme, type Theme } from "./ThemeProvider";

interface ThemeMode {
  label: string;
  next: Theme;
  icon: LucideIcon;
}
class ThemeModes {
  static readonly choices: Record<Theme, ThemeMode> = {
    light: { label: "浅色模式", next: "dark", icon: Sun },
    dark: { label: "深色模式", next: "system", icon: Moon },
    system: { label: "跟随系统", next: "light", icon: Monitor },
  };
}

/** 图标表达所选偏好；系统模式始终显示显示器，不随实际亮暗改变图标。 */
export function ThemeMenu() {
  const { theme, setTheme, status } = useTheme();
  const current = ThemeModes.choices[theme];
  const next = ThemeModes.choices[current.next];
  const Icon = current.icon;
  return (
    <IconButton
      variant="quiet"
      label={`当前${current.label}，切换为${next.label}`}
      aria-disabled={status !== "ready"}
      onClick={() => {
        if (status === "ready") setTheme(current.next);
      }}
    >
      <Icon size={17} aria-hidden="true" />
    </IconButton>
  );
}
