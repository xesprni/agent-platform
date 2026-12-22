/** 验证账号快照与旧浏览器偏好互相独立，以及权威回执、冲突和跨身份取消。 */
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError } from "../api/client";
import { TestStorage } from "../test-support/storage";
import { AccountThemeProvider, ThemeSettings, useTheme } from "./ThemeProvider";
import { readAccountTheme, writeAccountTheme } from "./accountThemeApi";
import { ThemeDefaults, type UserThemeView } from "./preferences";

vi.mock("./accountThemeApi");
const defaults = ThemeDefaults.preferences;

function Controls() {
  const controller = useTheme();
  return (
    <>
      <output>
        {controller.status} {controller.preferences.palette} {controller.error}
      </output>
      <button
        onClick={() =>
          void controller.savePreferences({
            ...controller.preferences,
            palette: "aurora",
          })
        }
      >
        保存极光
      </button>
      <button onClick={controller.reload}>读取账号设置</button>
    </>
  );
}

function account(key: string) {
  return (
    <AccountThemeProvider key={key} accountKey={key}>
      <Controls />
    </AccountThemeProvider>
  );
}

beforeEach(() => {
  vi.stubGlobal("localStorage", new TestStorage());
  localStorage.setItem(ThemeSettings.storageKey, "dark");
  vi.mocked(readAccountTheme).mockResolvedValue({
    revision: 0,
    preferences: { ...defaults, mode: "light" },
  });
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  vi.unstubAllGlobals();
});

it("仅采用账号快照；写入冲突不应用草稿或重发，重新读取后采用远端版本", async () => {
  vi.mocked(writeAccountTheme).mockRejectedValue(
    new ApiError(409, "THEME_REVISION_CONFLICT", "主题已更新"),
  );
  render(account("tenant-A:alice"));
  await screen.findByText("ready orange");
  expect(document.documentElement).not.toHaveClass("dark");
  fireEvent.click(screen.getByText("保存极光"));
  await screen.findByText(/conflict orange 主题已更新/);
  expect(writeAccountTheme).toHaveBeenCalledExactlyOnceWith(
    {
      expected_revision: 0,
      preferences: { ...defaults, mode: "light", palette: "aurora" },
    },
    expect.any(AbortSignal),
  );
  expect(document.documentElement.dataset.palette).toBe("orange");
  vi.mocked(readAccountTheme).mockResolvedValue({
    revision: 2,
    preferences: { ...defaults, palette: "blue" },
  });
  fireEvent.click(screen.getByText("读取账号设置"));
  await screen.findByText("ready blue");
  expect(writeAccountTheme).toHaveBeenCalledTimes(1);
  expect(localStorage.getItem(ThemeSettings.storageKey)).toBe("dark");
});

it("同一请求只发送一次，切换账号后迟到的写入回执不能覆盖新用户", async () => {
  let finishSave: (view: UserThemeView) => void = () => {
    throw new Error("写入尚未开始");
  };
  vi.mocked(writeAccountTheme).mockImplementation(
    () =>
      new Promise<UserThemeView>((resolve) => {
        finishSave = resolve;
      }),
  );
  const page = render(account("tenant-A:alice"));
  await screen.findByText("ready orange");
  fireEvent.click(screen.getByText("保存极光"));
  fireEvent.click(screen.getByText("保存极光"));
  expect(writeAccountTheme).toHaveBeenCalledTimes(1);
  expect(document.documentElement.dataset.palette).toBe("orange");
  vi.mocked(readAccountTheme).mockResolvedValue({
    revision: 1,
    preferences: { ...defaults, palette: "green", font_size: "large" },
  });
  page.rerender(account("tenant-A:bob"));
  await screen.findByText("ready green");
  expect(vi.mocked(writeAccountTheme).mock.calls[0][1].aborted).toBe(true);
  await act(async () =>
    finishSave({
      revision: 1,
      preferences: { ...defaults, palette: "aurora" },
    }),
  );
  expect(document.documentElement.dataset.palette).toBe("green");
  expect(document.documentElement.dataset.fontSize).toBe("large");
});

it("同账号其他标签只广播新修订，收到通知后通过已认证接口读取", async () => {
  const view = render(account("test:notice"));
  await screen.findByText("ready orange");
  const channel = new BroadcastChannel("agent-platform:theme:test:notice");
  try {
    vi.mocked(readAccountTheme).mockResolvedValue({
      revision: 1,
      preferences: { ...defaults, palette: "ocean" },
    });
    channel.postMessage(1);
    await waitFor(() =>
      expect(document.documentElement.dataset.palette).toBe("ocean"),
    );
    expect(writeAccountTheme).not.toHaveBeenCalled();
  } finally {
    view.unmount();
    channel.close();
  }
});
