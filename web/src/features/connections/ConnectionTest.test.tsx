/** 探测请求使用合成回执，验证表单不登记和Toast/取消契约。 */
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import userEvent from "@testing-library/user-event";
import { ToastProvider } from "../../components/Toast";
import { ConnectionCreateForm } from "./ConnectionCreateForm";

function setup() {
  const created = vi.fn();
  const view = render(
    <ToastProvider>
      <ConnectionCreateForm canManage onCreated={created} />
    </ToastProvider>,
  );
  return { ...view, created, user: userEvent.setup() };
}
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("未填名称也可测试，按当前Doris版本及凭据发送且不登记/清空", async () => {
  const fetch = vi
    .fn()
    .mockResolvedValue(Response.json({ status: "PASSED", elapsed_ms: 9 }));
  vi.stubGlobal("fetch", fetch);
  const { user, created } = setup();
  await user.type(screen.getByLabelText("主机"), "source.invalid");
  await user.type(screen.getByLabelText("用户名"), "account");
  await user.type(screen.getByLabelText("密码"), "local-secret");
  await user.click(screen.getByRole("button", { name: "测试连接" }));
  expect(await screen.findByText("连接测试成功")).toBeVisible();
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch.mock.calls[0][0]).toContain("/connections/test");
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toMatchObject({
    kind: "doris",
    config: { doris_version: 4, host: "source.invalid" },
    credential: { username: "account", password: "local-secret" },
  });
  expect(JSON.parse(fetch.mock.calls[0][1].body)).not.toHaveProperty("name");
  expect(screen.getByLabelText("密码")).toHaveValue("local-secret");
  expect(created).not.toHaveBeenCalled();
});

it("失败显示错误Toast，保留草稿并可重试", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(
      Response.json(
        {
          error: {
            code: "CONNECTION_TEST_FAILED",
            message: "请检查地址与凭据",
          },
        },
        { status: 502 },
      ),
    ),
  );
  const { user } = setup();
  await user.type(screen.getByLabelText("主机"), "source.invalid");
  await user.click(screen.getByRole("button", { name: "测试连接" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("连接测试失败");
  expect(screen.getByLabelText("主机")).toHaveValue("source.invalid");
  expect(screen.getByRole("button", { name: "测试连接" })).toBeEnabled();
});

it("测试期间防重且禁止登记，卸载中止请求并忽略迟到回执", async () => {
  let finish: (response: Response) => void = () => undefined;
  const fetch = vi.fn<(url: string, options: RequestInit) => Promise<Response>>(
    () =>
      new Promise<Response>((resolve) => {
        finish = resolve;
      }),
  );
  vi.stubGlobal("fetch", fetch);
  const { user, unmount } = setup();
  await user.type(screen.getByLabelText("主机"), "source.invalid");
  const button = screen.getByRole("button", { name: "测试连接" });
  fireEvent.click(button);
  fireEvent.click(button);
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("button", { name: "登记连接" })).toBeDisabled();
  const signal = fetch.mock.calls[0][1].signal;
  unmount();
  expect(signal?.aborted).toBe(true);
  await act(async () =>
    finish(Response.json({ status: "PASSED", elapsed_ms: 1 })),
  );
  expect(screen.queryByText("连接测试成功")).not.toBeInTheDocument();
});
