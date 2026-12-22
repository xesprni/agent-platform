/** 主题偏好、系统变化和受限存储必须共享同一条解析路径。 */
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ThemeProvider, ThemeSettings, useTheme } from "./ThemeProvider";

// Node 26 未配置原生 localStorage 文件时返回 undefined；测试使用浏览器等价存储替身。
beforeEach(() => {
  const values = new Map<string, string>();
  vi.stubGlobal("localStorage", {
    get length() {
      return values.size;
    },
    key: (index: number) => [...values.keys()][index] ?? null,
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => {
      values.set(key, value);
    },
    removeItem: (key: string) => {
      values.delete(key);
    },
    clear: () => values.clear(),
  });
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  document.documentElement.classList.remove("dark");
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
function Example() {
  const { theme, resolvedTheme, setTheme } = useTheme();
  return (
    <>
      <output>
        {theme}:{resolvedTheme}
      </output>
      <button onClick={() => setTheme("light")}>浅色</button>
      <button onClick={() => setTheme("dark")}>深色</button>
      <button onClick={() => setTheme("system")}>系统</button>
    </>
  );
}
function media(initial: boolean) {
  let listener: () => void = () => undefined;
  const query = {
    matches: initial,
    addEventListener: vi.fn((_event: string, callback: () => void) => {
      listener = callback;
    }),
    removeEventListener: vi.fn(),
  };
  vi.stubGlobal("matchMedia", () => query);
  return {
    query,
    change(value: boolean) {
      act(() => {
        query.matches = value;
        listener();
      });
    },
  };
}
it("默认跟随系统，显式选择持久化并屏蔽后续系统变化，切回系统恢复监听", () => {
  const system = media(true);
  const view = render(
    <ThemeProvider>
      <Example />
    </ThemeProvider>,
  );
  expect(screen.getByRole("status")).toHaveTextContent("system:dark");
  expect(document.documentElement).toHaveClass("dark");
  fireEvent.click(screen.getByText("浅色"));
  expect(window.localStorage.getItem(ThemeSettings.storageKey)).toBe("light");
  system.change(false);
  system.change(true);
  expect(screen.getByRole("status")).toHaveTextContent("light:light");
  expect(document.documentElement).not.toHaveClass("dark");
  fireEvent.click(screen.getByText("系统"));
  expect(document.documentElement).toHaveClass("dark");
  view.unmount();
  expect(system.query.removeEventListener).toHaveBeenCalled();
});
it("读取已保存主题，跨标签页改变偏好并同步；存储写入失败仍可切换", () => {
  media(false);
  window.localStorage.setItem(ThemeSettings.storageKey, "dark");
  render(
    <ThemeProvider>
      <Example />
    </ThemeProvider>,
  );
  expect(document.documentElement).toHaveClass("dark");
  act(() => {
    window.localStorage.setItem(ThemeSettings.storageKey, "light");
    window.dispatchEvent(
      new StorageEvent("storage", { key: ThemeSettings.storageKey }),
    );
  });
  expect(screen.getByRole("status")).toHaveTextContent("light:light");
  vi.spyOn(window.localStorage, "setItem").mockImplementation(() => {
    throw new Error("存储受限");
  });
  fireEvent.click(screen.getByText("深色"));
  expect(document.documentElement).toHaveClass("dark");
});

it("存储读取拒绝时默认跟随系统且本地显示切换仍可用", () => {
  media(true);
  vi.spyOn(window.localStorage, "getItem").mockImplementation(() => {
    throw new Error("存储受限");
  });
  render(
    <ThemeProvider>
      <Example />
    </ThemeProvider>,
  );
  expect(screen.getByRole("status")).toHaveTextContent("system:dark");
  fireEvent.click(screen.getByText("浅色"));
  expect(document.documentElement).not.toHaveClass("dark");
});
