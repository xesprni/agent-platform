/** 首次设置使用真实页面与表单，网络边界模拟部署状态及写入响应丢失。 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { ApiError } from "../../api/client";
import { AuthProvider } from "./AuthProvider";
import { ConsoleEntry } from "./ConsoleEntry";
import { createAdministrator, readSetupStatus } from "./setupApi";

vi.mock("./setupApi");
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

function open() {
  render(
    <MemoryRouter>
      <AuthProvider>
        <ConsoleEntry />
      </AuthProvider>
    </MemoryRouter>,
  );
}

const password = "first-administrator-password";
async function fillForm(confirmation = password) {
  const button = await screen.findByRole("button", { name: "创建管理员账号" });
  for (const [label, value] of [
    ["管理员用户名", "first"],
    ["密码", password],
    ["确认密码", confirmation],
  ]) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  }
  return button;
}

it("核对密码后创建管理员，回到普通登录且只带入用户名", async () => {
  vi.mocked(readSetupStatus).mockResolvedValue({
    state: "required",
    password_min_length: 18,
  });
  vi.mocked(createAdministrator).mockResolvedValue({ completed: true });
  open();
  const button = await fillForm("a-different-password");
  expect(screen.queryByLabelText("初始化码")).not.toBeInTheDocument();
  expect(screen.getByLabelText("密码")).toHaveAttribute("minlength", "18");
  fireEvent.click(button);
  expect(await screen.findByText("两次输入的密码不一致")).toBeVisible();
  expect(createAdministrator).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("确认密码"), {
    target: { value: password },
  });
  fireEvent.click(button);
  await screen.findByRole("heading", { name: "登录管理台" });
  expect(createAdministrator).toHaveBeenCalledExactlyOnceWith({
    username: "first",
    password,
  });
  expect(screen.getByLabelText("用户名")).toHaveValue("first");
  expect(screen.getByLabelText("密码")).toHaveValue("");
});

it.each([
  new ApiError(409, "SETUP_COMPLETE", "已安装"),
  new TypeError("请求中断"),
])("重复安装或回执丢失时核验状态并转到登录", async (cause) => {
  vi.mocked(readSetupStatus)
    .mockResolvedValueOnce({ state: "required", password_min_length: 15 })
    .mockResolvedValue({ state: "complete", password_min_length: 15 });
  vi.mocked(createAdministrator).mockRejectedValue(cause);
  open();
  fireEvent.click(await fillForm());
  await screen.findByRole("heading", { name: "登录管理台" });
  expect(screen.getByLabelText("用户名")).toHaveValue("");
  expect(createAdministrator).toHaveBeenCalledTimes(1);
});

it("状态读取失败或等待管理员初始化时可以重试，且不开放创建入口", async () => {
  vi.mocked(readSetupStatus)
    .mockRejectedValueOnce(new Error("连接失败"))
    .mockResolvedValueOnce({ state: "pending", password_min_length: 15 })
    .mockResolvedValueOnce({ state: "required", password_min_length: 15 });
  open();
  expect(await screen.findByRole("alert")).toHaveTextContent("连接失败");
  fireEvent.click(screen.getByRole("button", { name: "重新检查" }));
  await screen.findByRole("heading", { name: "等待管理员初始化" });
  expect(screen.queryByLabelText("密码")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "重新检查" }));
  await screen.findByRole("heading", { name: "创建管理员账号" });
});
