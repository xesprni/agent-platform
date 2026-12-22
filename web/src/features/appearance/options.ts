/** 表单与冲突核对共用中文选项，每个字段只解释自身契约中的取值。 */
import {
  Monitor,
  Moon,
  PanelLeft,
  PanelLeftDashed,
  Sun,
  type LucideIcon,
} from "lucide-react";
import { appearancePalettes } from "../../theme/appearanceTokens";
import type { ThemePreferences } from "../../theme/preferences";

export type AppearanceField = Exclude<keyof ThemePreferences, "palette">;
export interface Choice<T extends string> {
  value: T;
  label: string;
  icon?: LucideIcon;
}

export const fieldLabels: Record<keyof ThemePreferences, string> = {
  palette: "主题色",
  mode: "显示模式",
  font_size: "界面字号",
  density: "内容密度",
  layout: "桌面导航",
};

export const fieldChoices: {
  [K in AppearanceField]: Choice<ThemePreferences[K]>[];
} = {
  mode: [
    { value: "system", label: "跟随系统", icon: Monitor },
    { value: "light", label: "浅色", icon: Sun },
    { value: "dark", label: "深色", icon: Moon },
  ],
  font_size: [
    { value: "small", label: "小号" },
    { value: "standard", label: "标准" },
    { value: "large", label: "大号" },
  ],
  density: [
    { value: "compact", label: "紧凑" },
    { value: "comfortable", label: "宽松" },
  ],
  layout: [
    { value: "standard", label: "经典", icon: PanelLeft },
    { value: "floating", label: "浮动", icon: PanelLeftDashed },
  ],
};

/** 展示冲突字段的具体选择，操作者可在采用新值前核对差异。 */
export function preferenceLabel(
  key: keyof ThemePreferences,
  value: ThemePreferences,
): string {
  if (key === "palette") return appearancePalettes[value.palette].label;
  if (key === "layout" && value.layout === "wide") return "经典（已收起）";
  return (
    fieldChoices[key].find((choice) => choice.value === value[key])?.label ??
    value[key]
  );
}
