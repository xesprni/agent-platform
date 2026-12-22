/** 登录失败不得伪造已登录状态；成功身份仅来自经过校验的服务端响应。 */
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "./AuthProvider";
import { LoginPage } from "./LoginPage";
import { api } from "../../api/client";
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

function renderLogin(onSubmit?: () => void) {
  return render(
    <MemoryRouter>
      <AuthProvider>
        <div onSubmitCapture={onSubmit}>
          <LoginPage />
        </div>
      </AuthProvider>
    </MemoryRouter>,
  );
}

it("鼠标和键盘都能切换密码显示，保留输入和自动填充且不提交登录", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(null, { status: 401 })),
  );
  const user = userEvent.setup();
  const submit = vi.fn();
  renderLogin(submit);
  const password = screen.getByLabelText("密码", { exact: true });
  const show = screen.getByRole("button", { name: "显示密码" });
  expect(password).toHaveAttribute("type", "password");
  expect(show).toHaveAttribute("aria-controls", password.id);
  await user.type(screen.getByLabelText("用户名"), "operator");
  await user.type(password, "example-login-password");
  await user.tab();
  expect(show).toHaveFocus();
  await user.keyboard("{Enter}");
  expect(password).toHaveAttribute("type", "text");
  expect(password).toHaveAttribute("autocomplete", "current-password");
  expect(password).toHaveValue("example-login-password");
  await user.click(screen.getByRole("button", { name: "隐藏密码" }));
  expect(password).toHaveAttribute("type", "password");
  expect(password).toHaveValue("example-login-password");
  expect(submit).not.toHaveBeenCalled();
});

it("无效凭据显示后端错误且不持久化 token", async () => {
  Object.defineProperty(navigator, "locks", {
    configurable: true,
    value: {
      request: async (
        _name: string,
        _options: unknown,
        callback: () => Promise<unknown>,
      ) => callback(),
    },
  });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) =>
      String(input).endsWith("/csrf")
        ? Response.json({ csrf_token: "synthetic-csrf" })
        : new Response(
            JSON.stringify({
              error: {
                code: "INVALID_CREDENTIALS",
                message: "用户名或密码错误",
              },
            }),
            { status: 401 },
          ),
    ),
  );
  renderLogin();
  fireEvent.change(screen.getByLabelText("用户名"), {
    target: { value: "operator" },
  });
  fireEvent.change(screen.getByLabelText("密码"), {
    target: { value: "wrong-test-password" },
  });
  fireEvent.click(screen.getByRole("button", { name: "显示密码" }));
  fireEvent.click(screen.getByRole("button", { name: "登录工作空间" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "用户名或密码错误",
  );
  expect(screen.getByLabelText("密码", { exact: true })).toHaveAttribute(
    "type",
    "password",
  );
  expect(api.token).toBeNull();
});
