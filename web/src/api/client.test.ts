/** 验证传输边界，不使用测试替身声称真实服务联调通过。 */
import { afterEach, expect, it, vi } from "vitest";
import { z } from "zod";
import { api, ApiError, ResponseContractError, errorMessage } from "./client";
afterEach(() => {
  api.setToken(null);
  api.setRefreshHandler();
  vi.unstubAllGlobals();
  sessionStorage.clear();
});
it("携带当前会话身份并拒绝错误响应", async () => {
  api.setToken("session-token");
  const transport = vi.fn().mockResolvedValue(
    new Response(
      JSON.stringify({
        error: { code: "REVISION_CONFLICT", message: "修订已更新" },
        trace_id: "trace-1",
      }),
      { status: 409 },
    ),
  );
  vi.stubGlobal("fetch", transport);
  await expect(
    api.request("/changes/x", z.object({ id: z.string() }), {
      method: "PATCH",
      body: { expected_revision: 1 },
    }),
  ).rejects.toMatchObject({
    code: "REVISION_CONFLICT",
    status: 409,
    traceId: "trace-1",
  });
  expect(
    new Headers(transport.mock.calls[0][1].headers).get("Authorization"),
  ).toBe("Bearer session-token");
});
it("401 清理 token 并通知会话层", async () => {
  api.setToken("expired");
  const listener = vi.fn();
  window.addEventListener("auth-expired", listener);
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(new Response("{}", { status: 401 })),
  );
  await expect(api.request("/auth/me", z.unknown())).rejects.toBeInstanceOf(
    ApiError,
  );
  expect(api.token).toBeNull();
  expect(listener).toHaveBeenCalledOnce();
  window.removeEventListener("auth-expired", listener);
});
it("拒绝契约不匹配的成功响应", async () => {
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValue(new Response('{"items":"invalid"}', { status: 200 })),
  );
  await expect(
    api.request("/policies", z.object({ items: z.array(z.unknown()) })),
  ).rejects.toBeInstanceOf(ResponseContractError);
});

it.each([
  ["/auth/password", "PUT"],
  ["/auth/reauthenticate", "POST"],
] as const)(
  "二次验证输错凭据时保留会话并交给表单更正：%s",
  async (path, method) => {
    api.setToken("current-session");
    const refresh = vi.fn();
    api.setRefreshHandler(refresh);
    const listener = vi.fn();
    window.addEventListener("auth-expired", listener);
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(
        Response.json(
          {
            error: {
              code: "REAUTHENTICATION_FAILED",
              message: "当前密码或验证因子不正确",
            },
          },
          { status: 401 },
        ),
      )
      .mockResolvedValueOnce(Response.json({ ok: true }));
    vi.stubGlobal("fetch", fetcher);
    try {
      await expect(
        api.request(path, z.unknown(), { method }),
      ).rejects.toMatchObject({
        status: 401,
        code: "REAUTHENTICATION_FAILED",
      });
      expect(api.token).toBe("current-session");
      expect(listener).not.toHaveBeenCalled();
      expect(refresh).not.toHaveBeenCalled();
      expect(fetcher).toHaveBeenCalledTimes(1);
      await expect(
        api.request("/auth/me", z.object({ ok: z.boolean() })),
      ).resolves.toEqual({ ok: true });
      expect(
        new Headers(fetcher.mock.calls[1][1].headers).get("Authorization"),
      ).toBe("Bearer current-session");
    } finally {
      window.removeEventListener("auth-expired", listener);
    }
  },
);

it.each(["", "<html>代理暂不可用</html>"])(
  "失败正文不可解析仍保留HTTP状态并提供中文错误：%s",
  async (body) => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(new Response(body, { status: 502 })),
    );
    await expect(api.request("/deliveries", z.unknown())).rejects.toMatchObject(
      { status: 502, code: "HTTP_ERROR", message: "请求失败（HTTP 502）" },
    );
  },
);

it("空401仍清理身份，成功空正文不被识别为可安全重发的业务拒绝", async () => {
  api.setToken("expired");
  const listener = vi.fn();
  window.addEventListener("auth-expired", listener);
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(new Response("", { status: 401 })),
  );
  await expect(api.request("/auth/me", z.unknown())).rejects.toMatchObject({
    status: 401,
  });
  expect(api.token).toBeNull();
  expect(listener).toHaveBeenCalledOnce();
  window.removeEventListener("auth-expired", listener);
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(new Response("", { status: 200 })),
  );
  let failure: unknown;
  try {
    await api.request("/resources/x", z.unknown(), { method: "DELETE" });
  } catch (cause) {
    failure = cause;
  }
  expect(failure).toBeInstanceOf(ResponseContractError);
  expect(failure).not.toBeInstanceOf(ApiError);
  expect(errorMessage(failure)).not.toMatch(/JSON|Unexpected/);
});

it("204保留显式null契约，成功非JSON也不误报成功", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(new Response(null, { status: 204 })),
  );
  await expect(
    api.request("/resources/x", z.null(), { method: "DELETE" }),
  ).resolves.toBeNull();
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(new Response("not json", { status: 200 })),
  );
  await expect(api.request("/policies", z.unknown())).rejects.toBeInstanceOf(
    ResponseContractError,
  );
});
