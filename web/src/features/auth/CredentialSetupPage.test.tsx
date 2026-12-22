/** 受限因子恢复只消费专用凭证，不产生登录状态，也不把凭证放进URL。 */
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { CredentialSetupPage } from "./CredentialSetupPage";
import { resetSession } from "./session";
import { api } from "../../api/client";
afterEach(() => {
  cleanup();
  resetSession();
  vi.unstubAllGlobals();
});
it("受限MFA恢复仅发送token和当前密码，成功后要求正常重登", async () => {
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
  const requests: { url: string; body: unknown }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      if (input.endsWith("/csrf"))
        return Response.json({ csrf_token: "synthetic-csrf" });
      requests.push({ url: input, body: JSON.parse(String(options?.body)) });
      return Response.json({ completed: true });
    }),
  );
  render(
    <MemoryRouter initialEntries={["/recover-mfa"]}>
      <CredentialSetupPage mode="recover-mfa" />
    </MemoryRouter>,
  );
  const user = userEvent.setup();
  await user.type(
    screen.getByLabelText("一次性凭证"),
    "synthetic-recovery-token",
  );
  await user.type(
    screen.getByLabelText("当前密码"),
    "existing-synthetic-password",
  );
  await user.click(screen.getByRole("button", { name: "验证并恢复 MFA" }));
  expect(await screen.findByRole("status")).toHaveTextContent("请正常重新登录");
  expect(requests).toEqual([
    {
      url: "/admin/riskcenter/auth/mfa/recover",
      body: {
        token: "synthetic-recovery-token",
        password: "existing-synthetic-password",
      },
    },
  ]);
  expect(api.token).toBeNull();
  expect(sessionStorage.getItem("agent-platform.access-token")).toBeNull();
  expect(screen.queryByLabelText("一次性凭证")).not.toBeInTheDocument();
});
