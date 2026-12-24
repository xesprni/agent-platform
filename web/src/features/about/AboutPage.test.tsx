/** 产品说明与部署健康状态独立。 */
import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { MemoryRouter } from "react-router-dom";
import AboutPage from "./AboutPage";

it("说明双库初始化、受控更新与对话编排能力", () => {
  render(
    <MemoryRouter>
      <AboutPage />
    </MemoryRouter>,
  );
  expect(
    screen.getByRole("heading", { name: "关于 Agent Platform" }),
  ).toBeVisible();
  expect(screen.getByText(/SQL Server 2022.*自动初始化/)).toBeVisible();
  expect(screen.getByText(/API Key.*设备码.*更新/)).toBeVisible();
  expect(
    screen.getByText(/Qwen Code.*Kimi Code CLI.*CodeBuddy.*iFlow.*TRAE CLI/),
  ).toBeVisible();
  expect(screen.getByText("Agent 编排与对话")).toBeVisible();
});
