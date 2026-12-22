/** 将控制台的明暗与品牌色传入 JDM，供其生成画布和弹层的交互颜色。 */
import type { ThemeConfig } from "@gorules/jdm-editor";
import { useMemo } from "react";
import { appearancePalettes } from "../../theme/appearanceTokens";
import { useTheme } from "../../theme/ThemeProvider";

/** SDK 接受具体色值；直接从已选预设读取，避免切换时读取上次渲染的 CSS。 */
export function useJdmTheme(): ThemeConfig {
  const { preferences, resolvedTheme } = useTheme();
  const colorPrimary =
    appearancePalettes[preferences.palette].primary[resolvedTheme];
  return useMemo(
    () => ({
      mode: resolvedTheme,
      token: { colorPrimary },
      components: { Button: { primaryColor: "var(--primary-foreground)" } },
    }),
    [colorPrimary, resolvedTheme],
  );
}
