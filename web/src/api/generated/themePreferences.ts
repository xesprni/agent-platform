/** 从账号主题接口生成的选项与默认值，使用 api:generate 更新。 */
export const themeOptions = {
  density: ["compact", "comfortable"],
  font_size: ["small", "standard", "large"],
  layout: ["standard", "floating", "wide"],
  mode: ["system", "light", "dark"],
  palette: [
    "orange",
    "graphite",
    "blue",
    "green",
    "violet",
    "rose",
    "ocean",
    "aurora",
    "sunset",
  ],
} as const;
export const defaultThemePreferences = {
  density: "compact",
  font_size: "standard",
  layout: "standard",
  mode: "system",
  palette: "orange",
} as const;
