/** 主题色预设同时驱动工作台、局部预览和需要具体色值的 JDM 画布。 */
import type { CSSProperties } from "react";
import type { Palette, ResolvedTheme } from "./preferences";

type ModeColors = Readonly<Record<ResolvedTheme, string>>;

interface AppearancePalette {
  readonly label: string;
  readonly family: "single" | "multi";
  readonly swatches: Readonly<Record<ResolvedTheme, readonly string[]>>;
  readonly primary: ModeColors;
  readonly companion: ModeColors;
}

function definePalette(
  label: string,
  primary: ModeColors,
  companion?: ModeColors,
): AppearancePalette {
  return {
    label,
    primary,
    companion: companion ?? primary,
    family: companion ? "multi" : "single",
    swatches: {
      light: companion ? [primary.light, companion.light] : [primary.light],
      dark: companion ? [primary.dark, companion.dark] : [primary.dark],
    },
  };
}

/** 浅色预设使用深色底白字，深色预设使用亮色底深字；多色预设在同一亮度范围配对。 */
export const appearancePalettes: Readonly<Record<Palette, AppearancePalette>> =
  {
    // 沿用接口的默认标识，旧账号和恢复默认操作都采用同一套商务蓝，无需改写偏好。
    orange: definePalette("商务蓝", { light: "#194b9d", dark: "#99beff" }),
    graphite: definePalette("石墨灰", { light: "#414751", dark: "#c4cbd5" }),
    blue: definePalette("经典蓝", { light: "#245bbb", dark: "#91bbff" }),
    green: definePalette("森林绿", { light: "#21704d", dark: "#7ad5aa" }),
    violet: definePalette("鸢尾紫", { light: "#7042ad", dark: "#c6a3ff" }),
    rose: definePalette("玫瑰红", { light: "#ae365c", dark: "#ffa0bb" }),
    ocean: definePalette(
      "海潮",
      { light: "#245caf", dark: "#91bcff" },
      { light: "#06736e", dark: "#63dbce" },
    ),
    aurora: definePalette(
      "极光",
      { light: "#6542a8", dark: "#bc9eff" },
      { light: "#04766d", dark: "#71dfcc" },
    ),
    sunset: definePalette(
      "晚霞",
      { light: "#aa325b", dark: "#ff9aba" },
      { light: "#a34c18", dark: "#ffb37b" },
    ),
  };

type PaletteStyle = CSSProperties & Record<`--${string}`, string>;

/** 生成所选模式的局部变量。多色的辅助色用于选中项和渐变，业务状态色由设计系统单独提供。 */
export function paletteStyle(
  palette: Palette,
  mode: ResolvedTheme,
): PaletteStyle {
  const preset = appearancePalettes[palette];
  const primary = preset.primary[mode];
  const companion = preset.companion[mode];
  // 空值使默认蓝复用 tokens.css 原有的浅色和深色值，也能清除上次预设的内联覆盖。
  const dark = mode === "dark";
  const useDefault = palette === "orange";
  const edge = dark ? "white" : "black";
  const surface = dark ? "#202024" : "white";
  const hover = `color-mix(in srgb, ${primary} 84%, ${edge})`;
  return {
    "--primary-light": preset.primary.light,
    "--primary-dark": preset.primary.dark,
    "--primary": primary,
    "--companion": companion,
    "--primary-fill":
      preset.family === "multi"
        ? `linear-gradient(110deg, ${primary}, ${companion})`
        : primary,
    "--primary-foreground": !useDefault && dark ? "#14181f" : "",
    "--accent-hover": useDefault ? "" : hover,
    "--accent-background": useDefault
      ? ""
      : `color-mix(in srgb, ${companion} ${dark ? 18 : 9}%, ${surface})`,
    "--accent-foreground": useDefault
      ? ""
      : `color-mix(in srgb, ${companion} 84%, ${edge})`,
    "--selection": useDefault
      ? ""
      : `color-mix(in srgb, ${companion} 32%, ${surface})`,
    "--focus-start": useDefault ? "" : hover,
    "--focus-end": useDefault ? "" : companion,
  };
}

/** 在 React 更新根元素时同步应用调色值；重复调用仅替换本模块维护的属性。 */
export function applyPalette(
  element: HTMLElement,
  palette: Palette,
  mode: ResolvedTheme,
): void {
  for (const [name, value] of Object.entries(paletteStyle(palette, mode))) {
    element.style.setProperty(name, value);
  }
}
