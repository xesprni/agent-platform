/** 窄屏导航使用非阻塞站内抽屉；切换模块后关闭并保留正常路由。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { Layout } from "./Layout";
import { navigationTitle } from "./navigation";
import { TestStorage } from "../test-support/storage";
import { AccountThemeProvider } from "../theme/ThemeProvider";
import { ThemeDefaults, type UserThemeView } from "../theme/preferences";
import { readAccountTheme, writeAccountTheme } from "../theme/accountThemeApi";
vi.mock("../theme/accountThemeApi");
vi.mock("../features/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { tenant_id: "test-tenant", username: "operator" },
    logout: vi.fn(),
    can: () => false,
  }),
}));
beforeEach(() => {
  vi.stubGlobal("localStorage", new TestStorage());
  let view: UserThemeView = {
    revision: 0,
    preferences: ThemeDefaults.preferences,
  };
  vi.mocked(readAccountTheme).mockImplementation(async () => view);
  vi.mocked(writeAccountTheme).mockImplementation(async (command) => {
    view = {
      revision: command.expected_revision + 1,
      preferences: command.preferences,
    };
    return view;
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function renderDraftPage() {
  return render(
    <AccountThemeProvider accountKey="test-operator">
      <MemoryRouter initialEntries={["/policies"]}>
        <Routes>
          <Route element={<Layout />}>
            <Route
              path="policies"
              element={<input aria-label="未保存草稿" />}
            />
          </Route>
        </Routes>
      </MemoryRouter>
    </AccountThemeProvider>,
  );
}

it("隐藏和展开导航保留页面实例、草稿和开关焦点，刷新记住偏好", async () => {
  const user = userEvent.setup();
  const page = renderDraftPage();
  const draft = screen.getByRole("textbox", { name: "未保存草稿" });
  await user.type(draft, "正在编辑");
  const sidebar = screen.getByRole("complementary", { name: "工作空间导航" });
  const toggle = screen.getByRole("button", { name: "隐藏侧边栏" });
  await user.click(toggle);
  expect(sidebar).toHaveAttribute("hidden");
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  expect(toggle).toHaveFocus();
  expect(draft).toHaveValue("正在编辑");
  expect(screen.getByRole("textbox", { name: "未保存草稿" })).toBe(draft);
  page.unmount();
  renderDraftPage();
  await screen.findByRole("button", { name: "展开侧边栏" });
  expect(screen.queryByRole("complementary")).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "展开侧边栏" }));
  expect(screen.getByRole("complementary")).not.toHaveAttribute("hidden");
});

it("桌面导航隐藏时仍可打开手机抽屉", async () => {
  const user = userEvent.setup();
  renderDraftPage();
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "隐藏侧边栏" })).toHaveAttribute(
      "aria-disabled",
      "false",
    ),
  );
  await user.click(screen.getByRole("button", { name: "隐藏侧边栏" }));
  await user.click(screen.getByRole("button", { name: "打开导航" }));
  const drawer = screen.getByRole("dialog", {
    name: "Agent Platform 工作空间",
  });
  expect(
    within(drawer).getByRole("link", { name: "工作流列表" }),
  ).toBeVisible();
  await user.click(within(drawer).getByRole("button", { name: "关闭侧栏" }));
  expect(
    screen.getByRole("button", { name: "展开侧边栏" }),
  ).toBeInTheDocument();
});

it("浏览器存储不可用时仍可隐藏与展开", async () => {
  vi.spyOn(localStorage, "getItem").mockImplementation(() => {
    throw new Error("存储不可用");
  });
  vi.spyOn(localStorage, "setItem").mockImplementation(() => {
    throw new Error("存储不可用");
  });
  const user = userEvent.setup();
  renderDraftPage();
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "隐藏侧边栏" })).toHaveAttribute(
      "aria-disabled",
      "false",
    ),
  );
  await user.click(screen.getByRole("button", { name: "隐藏侧边栏" }));
  await user.click(screen.getByRole("button", { name: "展开侧边栏" }));
  expect(screen.getByRole("complementary")).not.toHaveAttribute("hidden");
});
it("站内导航跳转后关闭且退出隔离状态", async () => {
  const user = userEvent.setup();
  render(
    <MemoryRouter initialEntries={["/policies"]}>
      <Routes>
        <Route element={<Layout />}>
          <Route path="policies" element={<h1>策略内容</h1>} />
          <Route path="runs" element={<h1>运行内容</h1>} />
        </Route>
      </Routes>
    </MemoryRouter>,
  );
  const trigger = screen.getByRole("button", { name: "打开导航" });
  await user.click(trigger);
  const drawer = screen.getByRole("dialog", {
    name: "Agent Platform 工作空间",
  });
  expect(
    within(drawer).getByRole("button", { name: "关闭侧栏" }),
  ).toHaveFocus();
  const runs = within(drawer).getByRole("link", { name: "运行与追踪" });
  const group = runs.closest(".navigation-group");
  expect(group).toHaveTextContent("工作流管理");
  expect(group).toContainElement(
    within(drawer).getByRole("link", { name: "工作流列表" }),
  );
  await user.click(runs);
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "运行内容" })).toBeInTheDocument();
  expect(document.body.style.overflow).not.toBe("hidden");
});
it("关闭导航返回入口焦点，不改变当前路由", async () => {
  const user = userEvent.setup();
  render(
    <MemoryRouter initialEntries={["/policies"]}>
      <Routes>
        <Route element={<Layout />}>
          <Route path="policies" element={<h1>策略内容</h1>} />
        </Route>
      </Routes>
    </MemoryRouter>,
  );
  const trigger = screen.getByRole("button", { name: "打开导航" });
  await user.click(trigger);
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(trigger).toHaveFocus();
  expect(screen.getByRole("heading", { name: "策略内容" })).toBeInTheDocument();
});
it("路由标题按完整段匹配详情与未知路由", () => {
  expect(navigationTitle("/policies/policy-id")).toBe("工作流列表");
  expect(navigationTitle("/policies-other")).toBe("工作空间");
});

it("历史报告归属运行证据，顶栏只保留品牌且不误匹配相近路径", () => {
  render(
    <MemoryRouter initialEntries={["/history/reports/report-id"]}>
      <Routes>
        <Route element={<Layout />}>
          <Route path="history/reports/:id" element={<h1>报告正文</h1>} />
        </Route>
      </Routes>
    </MemoryRouter>,
  );
  expect(screen.getByRole("link", { name: "运行与追踪" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  expect(screen.getByRole("link", { name: "运行与追踪" })).toHaveClass(
    "active",
  );
  expect(screen.getByRole("banner")).toHaveTextContent("Agent Platform");
  expect(screen.getByRole("banner")).not.toHaveTextContent("运行与追踪");
  expect(navigationTitle("/history-other")).toBe("工作空间");
});

it("浮动模式下顶栏不显示侧栏按钮，边缘悬停滑出，点击固定后恢复经典收起展开逻辑", async () => {
  const user = userEvent.setup();
  let view: UserThemeView = {
    revision: 1,
    preferences: { ...ThemeDefaults.preferences, layout: "floating" },
  };
  vi.mocked(readAccountTheme).mockImplementation(async () => view);
  vi.mocked(writeAccountTheme).mockImplementation(async (command) => {
    view = {
      revision: command.expected_revision + 1,
      preferences: command.preferences,
    };
    return view;
  });
  render(
    <AccountThemeProvider accountKey="test-operator-floating">
      <MemoryRouter initialEntries={["/policies"]}>
        <Routes>
          <Route element={<Layout />}>
            <Route
              path="policies"
              element={<input aria-label="未保存草稿" />}
            />
            <Route path="runs" element={<h1>运行内容</h1>} />
          </Route>
        </Routes>
      </MemoryRouter>
    </AccountThemeProvider>,
  );
  const draft = screen.getByRole("textbox", { name: "未保存草稿" });
  await user.type(draft, "保留草稿");
  await waitFor(() =>
    expect(document.getElementById("workspace-sidebar")).toHaveClass(
      "sidebar--floating",
    ),
  );
  expect(
    screen.queryByRole("button", { name: "隐藏侧边栏" }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "展开侧边栏" }),
  ).not.toBeInTheDocument();

  const sidebar = document.getElementById("workspace-sidebar")!;
  expect(sidebar).not.toHaveClass("sidebar--floating-open");
  expect(sidebar).toHaveAttribute("aria-hidden", "true");
  expect(sidebar).toHaveAttribute("inert");

  const hoverZone = document.querySelector("[data-sidebar-hover-zone]");
  expect(hoverZone).not.toBeNull();
  fireEvent.mouseEnter(hoverZone!);
  expect(sidebar).toHaveClass("sidebar--floating-open");
  expect(sidebar).not.toHaveAttribute("aria-hidden");
  expect(sidebar).not.toHaveAttribute("inert");

  await user.keyboard("{Escape}");
  expect(sidebar).not.toHaveClass("sidebar--floating-open");
  expect(sidebar).toHaveAttribute("aria-hidden", "true");

  fireEvent.mouseEnter(document.querySelector("[data-sidebar-hover-zone]")!);
  await user.click(within(sidebar).getByRole("button", { name: "固定到左侧" }));
  expect(draft).toHaveValue("保留草稿");
  expect(screen.getByRole("textbox", { name: "未保存草稿" })).toBe(draft);
  expect(screen.getByRole("complementary")).not.toHaveClass(
    "sidebar--floating",
  );
  const collapse = await screen.findByRole("button", { name: "隐藏侧边栏" });
  await user.click(collapse);
  expect(sidebar).toHaveAttribute("hidden");
  expect(
    screen.getByRole("button", { name: "展开侧边栏" }),
  ).toBeInTheDocument();
});

it("系统设置提供平台说明入口", async () => {
  renderDraftPage();
  expect(await screen.findByRole("link", { name: "系统设置" })).toHaveAttribute(
    "href",
    "/settings",
  );
});

it.each([
  ["/bots", "助手团队"],
  ["/knowledge", "知识与技能"],
  ["/knowledge-bases/old", "知识与技能"],
  ["/system/updates", "系统设置"],
])("常用入口 %s 单独高亮且不展开高级能力", (path, title) => {
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route element={<Layout />}>
          <Route path="*" element={<h1>内容</h1>} />
        </Route>
      </Routes>
    </MemoryRouter>,
  );
  expect(screen.getByRole("link", { name: title })).toHaveAttribute(
    "aria-current",
    "page",
  );
  expect(screen.getAllByRole("link", { current: "page" })).toHaveLength(1);
  expect(screen.getByRole("button", { name: "高级能力" })).toHaveAttribute(
    "aria-expanded",
    "false",
  );
});
