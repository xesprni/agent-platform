/** 主题按钮直接改变显示偏好；点击及原生键盘激活均只前进一步。 */
import { act, cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ThemeMenu } from "./ThemeMenu";
import { ThemeProvider, ThemeSettings } from "./ThemeProvider";

beforeEach(() => {
  const values = new Map<string, string>();
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value),
  });
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
});
afterEach(() => {
  cleanup();
  document.documentElement.classList.remove("dark");
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("点击按浅色、深色、系统、浅色循环并保存偏好，不打开菜单", async () => {
  const user = userEvent.setup();
  window.localStorage.setItem(ThemeSettings.storageKey, "light");
  render(
    <ThemeProvider>
      <ThemeMenu />
    </ThemeProvider>,
  );
  const button = screen.getByRole("button", {
    name: "当前浅色模式，切换为深色模式",
  });
  expect(button.querySelector(".lucide-sun")).not.toBeNull();
  await user.click(button);
  expect(button).toHaveAccessibleName("当前深色模式，切换为跟随系统");
  expect(button.querySelector(".lucide-moon")).not.toBeNull();
  expect(document.documentElement).toHaveClass("dark");
  expect(window.localStorage.getItem(ThemeSettings.storageKey)).toBe("dark");
  await user.click(button);
  expect(button).toHaveAccessibleName("当前跟随系统，切换为浅色模式");
  expect(button.querySelector(".lucide-monitor")).not.toBeNull();
  expect(document.documentElement).not.toHaveClass("dark");
  expect(window.localStorage.getItem(ThemeSettings.storageKey)).toBe("system");
  await user.click(button);
  expect(button).toHaveAccessibleName("当前浅色模式，切换为深色模式");
  expect(window.localStorage.getItem(ThemeSettings.storageKey)).toBe("light");
  expect(screen.queryByRole("menu")).toBeNull();
  expect(button).not.toHaveAttribute("aria-haspopup");
});

it("系统亮暗变化继续显示系统图标，说明当前偏好及下一步", () => {
  let changed: () => void = () => undefined;
  const media = {
    matches: false,
    addEventListener: (_event: string, listener: () => void) => {
      changed = listener;
    },
    removeEventListener: vi.fn(),
  };
  vi.stubGlobal("matchMedia", () => media);
  render(
    <ThemeProvider>
      <ThemeMenu />
    </ThemeProvider>,
  );
  const button = screen.getByRole("button", {
    name: "当前跟随系统，切换为浅色模式",
  });
  expect(button.querySelector(".lucide-monitor")).not.toBeNull();
  expect(document.documentElement).not.toHaveClass("dark");
  act(() => {
    media.matches = true;
    changed();
  });
  expect(document.documentElement).toHaveClass("dark");
  expect(button).toHaveAccessibleName("当前跟随系统，切换为浅色模式");
  expect(button.querySelector(".lucide-monitor")).not.toBeNull();
});

it("Enter和空格沿用原生按钮激活，每次只切换一次且保留焦点", async () => {
  const user = userEvent.setup();
  window.localStorage.setItem(ThemeSettings.storageKey, "light");
  render(
    <ThemeProvider>
      <ThemeMenu />
    </ThemeProvider>,
  );
  const button = screen.getByRole("button", {
    name: "当前浅色模式，切换为深色模式",
  });
  await user.tab();
  expect(button).toHaveFocus();
  await user.keyboard("{Enter}");
  expect(button).toHaveAccessibleName("当前深色模式，切换为跟随系统");
  expect(window.localStorage.getItem(ThemeSettings.storageKey)).toBe("dark");
  await user.keyboard(" ");
  expect(button).toHaveAccessibleName("当前跟随系统，切换为浅色模式");
  expect(window.localStorage.getItem(ThemeSettings.storageKey)).toBe("system");
  expect(button).toHaveFocus();
  expect(screen.queryByRole("menu")).toBeNull();
});
