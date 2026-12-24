/** 真实页面、主题 Provider 与数据路由一起验证，只替换本人主题读写边界。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { ApiError } from "../../api/client";
import { ToastProvider } from "../../components/ui";
import { AccountThemeProvider } from "../../theme/ThemeProvider";
import { ThemeMenu } from "../../theme/ThemeMenu";
import {
  readAccountTheme,
  writeAccountTheme,
} from "../../theme/accountThemeApi";
import { ThemeDefaults, type UserThemeView } from "../../theme/preferences";
import { ThemePage } from "./ThemePage";

vi.mock("../../theme/accountThemeApi", () => ({
  readAccountTheme: vi.fn(),
  writeAccountTheme: vi.fn(),
}));

let server: UserThemeView;

beforeEach(() => {
  server = { revision: 1, preferences: ThemeDefaults.preferences };
  vi.mocked(readAccountTheme).mockImplementation(async () => server);
  vi.mocked(writeAccountTheme).mockImplementation(async (body) => {
    server = { revision: server.revision + 1, preferences: body.preferences };
    return server;
  });
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

function mountPage() {
  const router = createMemoryRouter([{ path: "/", element: <ThemePage /> }]);
  render(
    <AccountThemeProvider accountKey="test:personal-theme">
      <ToastProvider>
        <ThemeMenu />
        <RouterProvider router={router} />
      </ToastProvider>
    </AccountThemeProvider>,
  );
  return userEvent.setup();
}

const radio = (label: string) => screen.getByRole("radio", { name: label });
const action = (label: string) => screen.getByRole("button", { name: label });

it("预览局部响应颜色、字号、布局、密度与模式，只在显式保存后全站生效", async () => {
  const user = mountPage();
  await vi.waitFor(() => expect(radio("商务蓝")).toBeEnabled());
  await user.click(radio("极光"));
  await user.click(radio("大号"));
  await user.click(radio("浮动"));
  await user.click(radio("宽松"));
  await user.click(radio("深色"));
  const preview = screen.getByRole("region", { name: "工作台预览" });
  expect(preview.querySelector("[data-theme]")).toHaveAttribute(
    "data-theme",
    "dark",
  );
  expect(preview.querySelector("[data-font-size]")).toHaveAttribute(
    "data-font-size",
    "large",
  );
  expect(preview.querySelector("[data-density]")).toHaveAttribute(
    "data-density",
    "comfortable",
  );
  expect(within(preview).getByLabelText("悬浮示例侧栏")).toBeInTheDocument();
  expect(document.documentElement).toHaveAttribute("data-palette", "orange");
  expect(writeAccountTheme).not.toHaveBeenCalled();
  await user.click(action("保存主题"));
  expect(writeAccountTheme).toHaveBeenCalledTimes(1);
  expect(server.preferences).toEqual({
    mode: "dark",
    palette: "aurora",
    font_size: "large",
    density: "comfortable",
    layout: "floating",
  });
  expect(document.documentElement).toHaveAttribute("data-palette", "aurora");
  expect(action("保存主题")).toBeDisabled();
  await user.click(action("恢复默认"));
  expect(radio("商务蓝")).toBeChecked();
  expect(radio("经典")).toBeChecked();
  expect(document.documentElement).toHaveAttribute("data-palette", "aurora");
  expect(writeAccountTheme).toHaveBeenCalledTimes(1);
});

it("顶栏改变独立字段时，无须重选正在编辑的配色，保存使用新修订", async () => {
  const user = mountPage();
  await vi.waitFor(() => expect(radio("经典蓝")).toBeEnabled());
  await user.click(radio("经典蓝"));
  await user.click(
    screen.getByRole("button", { name: /当前跟随系统，切换为浅色模式/ }),
  );
  expect(radio("浅色")).toBeChecked();
  expect(radio("经典蓝")).toBeChecked();
  await user.click(action("保存主题"));
  expect(writeAccountTheme).toHaveBeenLastCalledWith(
    {
      expected_revision: 2,
      preferences: {
        ...ThemeDefaults.preferences,
        mode: "light",
        palette: "blue",
      },
    },
    expect.any(AbortSignal),
  );
});

it.each(["采用最新值", "保留我的选择"])(
  "冲突保留草稿，重新读取后显式%s只处理重叠字段",
  async (choice) => {
    const user = mountPage();
    await vi.waitFor(() => expect(radio("海潮")).toBeEnabled());
    await user.click(radio("海潮"));
    await user.click(radio("大号"));
    server = {
      revision: 2,
      preferences: { ...ThemeDefaults.preferences, palette: "green" },
    };
    vi.mocked(writeAccountTheme).mockRejectedValueOnce(
      new ApiError(409, "THEME_REVISION_CONFLICT", "设置已更新"),
    );
    await user.click(action("保存主题"));
    expect(radio("海潮")).toBeChecked();
    expect(action("保存主题")).toBeDisabled();
    await user.click(action("重新读取"));
    expect(await screen.findByText(/主题色已有更新/)).toBeInTheDocument();
    expect(action("保存主题")).toBeDisabled();
    await user.click(action(choice));
    expect(radio(choice === "采用最新值" ? "森林绿" : "海潮")).toBeChecked();
    expect(radio("大号")).toBeChecked();
    await user.click(action("保存主题"));
    expect(server.preferences.palette).toBe(
      choice === "采用最新值" ? "green" : "ocean",
    );
    expect(server.preferences.font_size).toBe("large");
  },
);
