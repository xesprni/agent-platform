/** 通过实际顶栏切换，校验关于页的业务说明、支持范围和构建信息。 */
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { version } from "../../../package.json";
import { Layout } from "../../app/Layout";
import { consoleBuildMetaName } from "../../app/buildIdentity";
import { DebugModeProvider } from "../../components/DebugMode";
import { TestStorage } from "../../test-support/storage";
import AboutPage from "./AboutPage";

vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({ user: { username: "测试成员" }, can: () => false }),
}));

const fingerprint = "ab".repeat(32);
beforeEach(() => {
  vi.stubGlobal("localStorage", new TestStorage());
  const meta = document.createElement("meta");
  meta.name = consoleBuildMetaName;
  meta.content = fingerprint;
  document.head.append(meta);
});
afterEach(() => {
  cleanup();
  document.head.querySelector(`meta[name="${consoleBuildMetaName}"]`)?.remove();
  vi.unstubAllGlobals();
});

function renderAbout() {
  return render(
    <MemoryRouter initialEntries={["/about"]}>
      <DebugModeProvider>
        <Routes>
          <Route element={<Layout />}>
            <Route path="/about" element={<AboutPage />} />
          </Route>
        </Routes>
      </DebugModeProvider>
    </MemoryRouter>,
  );
}

function expectVersion() {
  expect(
    screen.getByRole("heading", { name: "关于 Agent Platform" }),
  ).toBeVisible();
  const info = within(screen.getByRole("region", { name: "系统信息" }));
  expect(info.getByText("应用版本")).toBeVisible();
  expect(info.getByText(version)).toBeVisible();
}

function expectBusinessView() {
  expectVersion();
  const summary = screen.getByRole("region", { name: "平台能力" });
  expect(
    within(summary)
      .getAllByRole("heading")
      .map((item) => item.textContent),
  ).toEqual(["智能对话", "知识与技能", "接入 AI 工具", "自动化任务"]);
  expect(summary).toHaveTextContent("部分工具仅支持查看版本");
  expect(document.body).not.toHaveTextContent(
    /执行架构|应用数据库|React|FastAPI|Celery|Redis|MySQL|SQL Server|初始化|迁移锁|管理台构建|指纹|固定依赖|执行预算|API Key|设备码|镜像|ZEN|Kafka/,
  );
  expect(document.body).not.toHaveTextContent(fingerprint);
}

it("默认只展示应用版本和日常用途，保留工具能力限制", () => {
  renderAbout();
  expectBusinessView();
});

it("开启调试后展示双库初始化、受控更新、对话编排与构建信息", async () => {
  const user = userEvent.setup();
  renderAbout();
  await user.click(screen.getByRole("button", { name: "调试模式" }));
  expectVersion();
  expect(screen.getByText("执行架构")).toBeVisible();
  expect(
    screen.getByText(/React.*FastAPI.*Celery Worker.*Redis/),
  ).toBeVisible();
  expect(screen.getByText("应用数据库")).toBeVisible();
  expect(
    screen.getByText(/MySQL 8.*SQL Server 2022.*自动初始化.*迁移锁/),
  ).toBeVisible();
  expect(screen.getByText(/API Key.*设备码.*更新/)).toBeVisible();
  expect(
    screen.getByText(
      /Qwen Code.*Kimi Code CLI.*CodeBuddy.*iFlow.*TRAE CLI 仅检测版本/,
    ),
  ).toBeVisible();
  expect(screen.getByText("Agent 编排与对话")).toBeVisible();
  expect(screen.getByText(/ZEN.*Kafka/)).toBeVisible();
  expect(screen.getByText(fingerprint)).toBeVisible();
});

it("关闭调试立刻移除技术信息，重新进入仍显示业务说明", async () => {
  const user = userEvent.setup();
  const page = renderAbout();
  await user.click(screen.getByRole("button", { name: "调试模式" }));
  expect(screen.getByText(fingerprint)).toBeVisible();
  await user.click(screen.getByRole("button", { name: "调试模式已开启" }));
  expectBusinessView();
  page.unmount();
  renderAbout();
  expectBusinessView();
});
