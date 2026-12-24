/** 合成传输验证轮换协调；不冒充真实Cookie、MySQL或跨浏览器证据。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { refreshSession, resetSession, authRequest } from "./session";
import { api, ApiClient } from "../../api/client";
import { z } from "zod";
let queue = Promise.resolve();
beforeEach(() => {
  resetSession();
  queue = Promise.resolve();
  Object.defineProperty(navigator, "locks", {
    configurable: true,
    value: {
      request: (
        _name: string,
        _options: unknown,
        callback: () => Promise<unknown>,
      ) => {
        const next = queue.then(callback);
        queue = next.then(
          () => undefined,
          () => undefined,
        );
        return next;
      },
    },
  });
});
afterEach(() => {
  api.setRefreshHandler();
  resetSession();
  vi.unstubAllGlobals();
  sessionStorage.clear();
});
const user = {
  id: "account-1",
  tenant_id: "test",
  username: "operator",
  permissions: ["read"],
  mfa_enabled: false,
};
function complete(token = "memory-only") {
  return {
    access_token: token,
    token_type: "bearer",
    user,
    expires_in: 3600,
    session_expires_at: new Date(Date.now() + 172800000).toISOString(),
    csrf_token: "csrf-rotated",
  };
}
it("同标签并发刷新只轮换一次，令牌不进入任何浏览器存储", async () => {
  sessionStorage.setItem("agent-platform.access-token", "legacy-secret");
  const requests: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      requests.push(input);
      return Response.json(
        input.endsWith("/csrf") ? { csrf_token: "csrf-bootstrap" } : complete(),
      );
    }),
  );
  const first = refreshSession();
  const second = refreshSession();
  expect(first).toBe(second);
  await first;
  expect(requests.filter((path) => path.endsWith("/refresh"))).toHaveLength(1);
  expect(api.token).toBe("memory-only");
  expect(sessionStorage.getItem("agent-platform.access-token")).toBeNull();
  expect(sessionStorage.length).toBe(0);
});
it("刷新与敏感认证写共享锁，写入使用最新cookie绑定CSRF", async () => {
  const headers: string[] = [];
  let csrfVersion = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      if (input.endsWith("/csrf"))
        return Response.json({ csrf_token: `csrf-${csrfVersion}` });
      headers.push(new Headers(options?.headers).get("X-CSRF-Token") ?? "");
      if (input.endsWith("/refresh")) {
        csrfVersion += 1;
        return Response.json(complete());
      }
      return Response.json({ completed: true });
    }),
  );
  await Promise.all([
    refreshSession(),
    authRequest("/auth/example", z.object({ completed: z.boolean() }), {}),
  ]);
  expect(headers).toEqual(["csrf-0", "csrf-1"]);
});
it("注销世代变化后丢弃迟到刷新，不恢复旧身份", async () => {
  let resolve: ((value: Response) => void) | undefined;
  vi.stubGlobal(
    "fetch",
    vi.fn((input: string) =>
      input.endsWith("/csrf")
        ? Promise.resolve(Response.json({ csrf_token: "csrf" }))
        : new Promise<Response>((done) => {
            resolve = done;
          }),
    ),
  );
  const pending = refreshSession();
  await vi.waitFor(() => expect(resolve).toBeDefined());
  resetSession();
  resolve?.(Response.json(complete("old-token")));
  await expect(pending).rejects.toMatchObject({ name: "AbortError" });
  expect(api.token).toBeNull();
});
it("只重试明确过期GET，写入401零刷新且不重发", async () => {
  const client = new ApiClient();
  client.setToken("expired");
  const refresh = vi.fn(async () => {
    client.setToken("fresh", true);
  });
  client.setRefreshHandler(refresh);
  let calls = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => {
      calls += 1;
      return calls === 1
        ? Response.json(
            { error: { code: "AUTH_TOKEN_EXPIRED", message: "过期" } },
            { status: 401 },
          )
        : Response.json({ ok: true });
    }),
  );
  await expect(
    client.request("/read", z.object({ ok: z.boolean() })),
  ).resolves.toEqual({ ok: true });
  expect(refresh).toHaveBeenCalledOnce();
  calls = 0;
  refresh.mockClear();
  await expect(
    client.request("/write", z.unknown(), { method: "POST", body: {} }),
  ).rejects.toMatchObject({ status: 401 });
  expect(refresh).not.toHaveBeenCalled();
  expect(calls).toBe(1);
});
it("旧身份迟到401不清除新登录，也不把旧请求重放到新身份", async () => {
  const client = new ApiClient();
  client.setToken("old");
  let done: ((value: Response) => void) | undefined;
  vi.stubGlobal(
    "fetch",
    vi.fn(
      () =>
        new Promise<Response>((resolve) => {
          done = resolve;
        }),
    ),
  );
  const pending = client.request("/old", z.unknown());
  client.setToken("new-login");
  done?.(
    Response.json(
      { error: { code: "AUTH_TOKEN_EXPIRED", message: "过期" } },
      { status: 401 },
    ),
  );
  await expect(pending).rejects.toMatchObject({ name: "AbortError" });
  expect(client.token).toBe("new-login");
});

it("排队的旧身份安全动作在注销后不取得新Bearer发送", async () => {
  let release: (() => void) | undefined;
  queue = new Promise<void>((resolve) => {
    release = resolve;
  });
  const fetcher = vi.fn();
  vi.stubGlobal("fetch", fetcher);
  const pending = authRequest("/auth/reauthenticate", z.unknown(), {
    password: "synthetic-old-password",
  });
  resetSession();
  api.setToken("new-identity");
  release?.();
  await expect(pending).rejects.toMatchObject({ name: "AbortError" });
  expect(fetcher).not.toHaveBeenCalled();
  expect(api.token).toBe("new-identity");
});

it("新访客未携带续期 Cookie 时不发出注定被拒的刷新", async () => {
  const request = vi.fn(async () =>
    Response.json({ csrf_token: "bootstrap", has_refresh_cookie: false }),
  );
  vi.stubGlobal("fetch", request);
  await expect(refreshSession()).rejects.toMatchObject({ status: 401 });
  expect(request).toHaveBeenCalledOnce();
});
