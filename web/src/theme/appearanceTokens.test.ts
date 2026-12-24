/** 预览与工作台用同一套选项，切回默认主题时应移除上次配色的内联覆盖。 */
import { expect, it } from "vitest";
import {
  appearancePalettes,
  applyPalette,
  paletteStyle,
} from "./appearanceTokens";
import { themeOptions } from "../api/generated/themePreferences";

it("每个服务端允许的配色均有明暗主色，只有多色提供渐变", () => {
  for (const palette of themeOptions.palette) {
    const preset = appearancePalettes[palette];
    for (const mode of ["light", "dark"] as const) {
      const tokens = paletteStyle(palette, mode);
      expect(tokens["--primary"]).toBe(preset.primary[mode]);
      if (preset.family === "multi") {
        expect(tokens["--primary-fill"]).toContain("linear-gradient(");
        expect(tokens["--primary-fill"]).toContain(preset.companion[mode]);
        expect(tokens["--companion"]).not.toBe(tokens["--primary"]);
      } else {
        expect(tokens["--primary-fill"]).toBe(tokens["--primary"]);
      }
    }
  }
});

it("切回默认商务蓝后，悬停、焦点和选中项恢复设计系统的当前明暗值", () => {
  const root = document.createElement("div");
  applyPalette(root, "aurora", "dark");
  expect(root.style.getPropertyValue("--accent-background")).not.toBe("");
  expect(root.style.getPropertyValue("--primary-foreground")).not.toBe("");
  applyPalette(root, "orange", "light");
  expect(root.style.getPropertyValue("--accent-background")).toBe("");
  expect(root.style.getPropertyValue("--focus-end")).toBe("");
  expect(root.style.getPropertyValue("--primary-foreground")).toBe("");
  expect(root.style.getPropertyValue("--primary")).toBe("#194b9d");
  applyPalette(root, "orange", "dark");
  expect(root.style.getPropertyValue("--primary")).toBe("#99beff");
  expect(root.style.getPropertyValue("--primary-fill")).toBe("#99beff");
  expect(root.style.getPropertyValue("--focus-start")).toBe("");
});
