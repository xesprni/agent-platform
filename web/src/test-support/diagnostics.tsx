/** 既有证据、原始错误与技术字段的交互回归，显式使用技术支持视图。 */
import type { ReactNode } from "react";
import { render, type RenderOptions } from "@testing-library/react";
import { DebugModeProvider } from "../components/DebugMode";

function Enabled({ children }: { children: ReactNode }) {
  return <DebugModeProvider initial>{children}</DebugModeProvider>;
}
export function renderWithDiagnostics(
  ui: ReactNode,
  options?: Omit<RenderOptions, "wrapper">,
) {
  return render(ui, { ...options, wrapper: Enabled });
}
