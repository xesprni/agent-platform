/** 真实Provider验证MFA 挑战与权限精确匹配，使用合成传输。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider, useAuth } from "./AuthProvider";
import { LoginPage } from "./LoginPage";
import { resetSession } from "./session";
import { api } from "../../api/client";
import { TestStorage } from "../../test-support/storage";
import { DebugModeProvider, useDebugMode } from "../../components/DebugMode";
beforeEach(() => {
  resetSession();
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
});
afterEach(() => {
  cleanup();
  resetSession();
  vi.unstubAllGlobals();
});
function Current() {
  const auth = useAuth();
  return auth.user ? (
    <p>已登录，管理权限：{auth.can("accounts.manage") ? "有" : "无"}</p>
  ) : (
    <LoginPage />
  );
}
it("启用MFA的密码成功仅进入挑战，恢复码验证后建立内存会话", async () => {
  const bodies: unknown[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      if (input.endsWith("/csrf")) return Response.json({ csrf_token: "csrf" });
      if (input.endsWith("/refresh"))
        return Response.json(
          { error: { code: "UNAUTHENTICATED", message: "请登录" } },
          { status: 401 },
        );
      if (input.endsWith("/login"))
        return Response.json({
          next_step: "mfa",
          challenge_token: "synthetic-challenge",
          expires_at: new Date(Date.now() + 300000).toISOString(),
        });
      bodies.push(JSON.parse(String(options?.body)));
      return Response.json({
        access_token: "synthetic-access",
        token_type: "bearer",
        expires_in: 3600,
        session_expires_at: new Date(Date.now() + 172800000).toISOString(),
        user: {
          id: "u",
          tenant_id: "t",
          username: "operator",
          permissions: ["*", "admin"],
          mfa_enabled: true,
        },
      });
    }),
  );
  render(
    <MemoryRouter>
      <AuthProvider>
        <Current />
      </AuthProvider>
    </MemoryRouter>,
  );
  const user = userEvent.setup();
  await screen.findByRole("heading", { name: "登录管理台" });
  await user.type(screen.getByLabelText("用户名"), "operator");
  await user.type(screen.getByLabelText("密码"), "synthetic-password");
  await user.click(screen.getByRole("button", { name: "登录工作空间" }));
  await screen.findByRole("heading", { name: "验证第二因子" });
  expect(api.token).toBeNull();
  await user.click(screen.getByRole("combobox", { name: "验证方式" }));
  await user.click(screen.getByRole("option", { name: "恢复码" }));
  await user.type(screen.getByLabelText("恢复码"), "synthetic-recovery");
  await user.click(screen.getByRole("button", { name: "完成验证" }));
  expect(await screen.findByText("已登录，管理权限：无")).toBeInTheDocument();
  expect(bodies).toEqual([
    {
      challenge_token: "synthetic-challenge",
      recovery_code: "synthetic-recovery",
    },
  ]);
  expect(sessionStorage.getItem("agent-platform.access-token")).toBeNull();
});

it("空闲31分钟不会退出，固定48小时截止不能被刷新延长", async () => {
  vi.useFakeTimers();
  const absolute = new Date(Date.now() + 172800000).toISOString();
  let refreshes = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      if (input.endsWith("/csrf")) return Response.json({ csrf_token: "csrf" });
      refreshes += 1;
      return Response.json({
        access_token: `access-${refreshes}`,
        token_type: "bearer",
        expires_in: 3600,
        session_expires_at: absolute,
        user: {
          id: "u",
          tenant_id: "t",
          username: "operator",
          permissions: ["accounts.manage"],
          mfa_enabled: false,
        },
      });
    }),
  );
  const { act } = await import("@testing-library/react");
  try {
    await act(async () => {
      render(
        <MemoryRouter>
          <AuthProvider>
            <Current />
          </AuthProvider>
        </MemoryRouter>,
      );
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(31 * 60 * 1000);
    });
    expect(screen.getByText("已登录，管理权限：有")).toBeInTheDocument();
    expect(refreshes).toBe(1);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(29 * 60 * 1000);
    });
    for (let hour = 1; hour < 48; hour += 1) {
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3600 * 1000);
      });
    }
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(
      screen.getByRole("heading", { name: "登录管理台" }),
    ).toBeInTheDocument();
    expect(api.token).toBeNull();
    expect(refreshes).toBeLessThan(55);
  } finally {
    vi.useRealTimers();
  }
});

it("旧退出正文迟到完成不会清除随后建立的新会话", async () => {
  let releaseText: ((text: string) => void) | undefined;
  const session = (id: string) => ({
    access_token: `access-${id}`,
    token_type: "bearer",
    expires_in: 3600,
    session_expires_at: new Date(Date.now() + 172800000).toISOString(),
    user: {
      id,
      tenant_id: "t",
      username: id,
      permissions: ["read"],
      mfa_enabled: false,
      mfa_required: false,
    },
  });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      if (input.endsWith("/csrf")) return Response.json({ csrf_token: "csrf" });
      if (input.endsWith("/logout")) {
        const response = Response.json(null);
        Object.defineProperty(response, "text", {
          value: () =>
            new Promise<string>((resolve) => {
              releaseText = resolve;
            }),
        });
        return response;
      }
      return Response.json(session("old"));
    }),
  );
  function Switcher() {
    const auth = useAuth();
    return (
      <>
        <p>当前：{auth.user?.username}</p>
        <button onClick={auth.logout}>测试退出</button>
        <button onClick={() => auth.adopt(session("new"))}>测试新登录</button>
      </>
    );
  }
  render(
    <MemoryRouter>
      <AuthProvider>
        <Switcher />
      </AuthProvider>
    </MemoryRouter>,
  );
  const user = userEvent.setup();
  await screen.findByText("当前：old");
  await user.click(screen.getByRole("button", { name: "测试退出" }));
  await vi.waitFor(() => expect(releaseText).toBeDefined());
  await user.click(screen.getByRole("button", { name: "测试新登录" }));
  const { act } = await import("@testing-library/react");
  await act(async () => {
    releaseText?.("null");
  });
  expect(screen.getByText("当前：new")).toBeInTheDocument();
  expect(api.token).toBe("access-new");
});

it("续期仅令牌变化时复用上下文，角色和权限改变时立即更新", async () => {
  vi.useFakeTimers();
  const absolute = new Date(Date.now() + 3600000).toISOString();
  let revision = 0;
  const values: ReturnType<typeof useAuth>[] = [];
  function Observer() {
    const auth = useAuth();
    if (auth.user) values.push(auth);
    return null;
  }
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      if (input.endsWith("/csrf")) return Response.json({ csrf_token: "csrf" });
      revision++;
      const changed = revision > 2;
      return Response.json({
        access_token: "token-" + revision,
        token_type: "bearer",
        expires_in: 60,
        session_expires_at: absolute,
        user: {
          id: "u",
          tenant_id: "t",
          username: "operator",
          mfa_enabled: false,
          permissions: changed ? [] : ["read"],
          roles: [{ id: "r", code: "read", name: "读取", enabled: !changed }],
        },
      });
    }),
  );
  const { act } = await import("@testing-library/react");
  try {
    await act(async () => {
      render(
        <AuthProvider>
          <Observer />
        </AuthProvider>,
      );
    });
    const first = values.at(-1);
    expect(first?.can("read")).toBe(true);
    const count = values.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30000);
    });
    expect(revision).toBe(2);
    expect(values.length).toBe(count);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30000);
    });
    expect(values.at(-1)?.user?.roles?.[0].enabled).toBe(false);
    expect(values.at(-1)?.can("read")).toBe(false);
  } finally {
    vi.useRealTimers();
  }
});

it("同一账号跨标签同步调试偏好，切换身份或正常退出后删除偏好", async () => {
  const key = "agent-platform.debug-mode";
  const store = new TestStorage();
  vi.stubGlobal("localStorage", store);
  const session = (id: string) => ({
    user: {
      id,
      tenant_id: "t",
      username: id,
      permissions: ["read"],
      mfa_enabled: false,
      mfa_required: false,
    },
    access_token: "session",
    token_type: "bearer",
    expires_in: 3600,
    session_expires_at: new Date(Date.now() + 7200000).toISOString(),
  });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string) => {
      if (path.endsWith("/csrf")) return Response.json({ csrf_token: "csrf" });
      if (path.endsWith("/logout")) return Response.json(null);
      return Response.json(session("一"));
    }),
  );
  function Switch() {
    const auth = useAuth();
    const debug = useDebugMode();
    return (
      <>
        <p>
          {auth.user?.id ?? "退出"}
          {debug.enabled ? "已开" : "已关"}
        </p>
        <button onClick={() => debug.setEnabled(true)}>开启</button>
        <button onClick={() => auth.adopt(session("二"))}>切换</button>
        <button onClick={auth.logout}>注销</button>
      </>
    );
  }
  render(
    <DebugModeProvider>
      <AuthProvider>
        <Switch />
      </AuthProvider>
    </DebugModeProvider>,
  );
  const user = userEvent.setup();
  await screen.findByText("一已关");
  await user.click(screen.getByText("开启"));
  expect(store.getItem(key)).toBe("true");
  for (const value of ["false", "true"]) {
    store.setItem(key, value);
    act(() => {
      window.dispatchEvent(
        new StorageEvent("storage", { key, newValue: value }),
      );
    });
    expect(
      screen.getByText(value === "true" ? "一已开" : "一已关"),
    ).toBeVisible();
  }
  await user.click(screen.getByText("切换"));
  expect(screen.getByText("二已关")).toBeVisible();
  expect(store.getItem(key)).toBeNull();
  await user.click(screen.getByText("开启"));
  await user.click(screen.getByText("注销"));
  expect(await screen.findByText("退出已关")).toBeVisible();
  expect(store.getItem(key)).toBeNull();
  expect(store.getItem("agent-platform.debug-owner")).toBeNull();
});

it("冷启动会话失效会清除调试偏好，匿名页忽略其他标签的开启事件", async () => {
  const key = "agent-platform.debug-mode";
  const owner = "agent-platform.debug-owner";
  const store = new TestStorage();
  vi.stubGlobal("localStorage", store);
  store.setItem(key, "true");
  store.setItem(owner, "历史账号");
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string) =>
      path.endsWith("/csrf")
        ? Response.json({ csrf_token: "csrf" })
        : Response.json({}, { status: 401 }),
    ),
  );
  function Status() {
    const { loading, user } = useAuth();
    const { enabled } = useDebugMode();
    if (loading || user) return null;
    return <span>{enabled ? "匿名调试已开启" : "匿名调试已关闭"}</span>;
  }
  render(
    <DebugModeProvider>
      <AuthProvider>
        <Status />
      </AuthProvider>
    </DebugModeProvider>,
  );
  expect(await screen.findByText("匿名调试已关闭")).toBeVisible();
  expect(store.getItem(key)).toBeNull();
  expect(store.getItem(owner)).toBeNull();
  store.setItem(owner, "另一账号");
  store.setItem(key, "true");
  for (const name of [owner, key]) {
    act(() => {
      window.dispatchEvent(new StorageEvent("storage", { key: name }));
    });
    expect(screen.getByText("匿名调试已关闭")).toBeVisible();
  }
});
