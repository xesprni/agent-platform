/** 只验证真实数据路由装配与身份深链；实际表单行为由各功能模块测试覆盖。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { applicationRoutes } from "./App";
import { resetSession } from "../features/auth/session";
import { api } from "../api/client";
import { ThemeDefaults } from "../theme/preferences";

vi.mock("../features/policies/PolicyCreatePage", () => ({
  PolicyCreatePage: () => <h1>策略创建任务</h1>,
}));
vi.mock("../features/runs/RunCreatePage", () => ({
  RunCreatePage: () => <h1>评估创建任务</h1>,
}));
vi.mock("../features/connections/ConnectionPages", () => ({
  ConnectionCreatePage: () => <h1>连接创建任务</h1>,
  ConnectionDetailPage: () => <h1>连接只读详情</h1>,
  ConnectionEditPage: () => <h1>连接编辑任务</h1>,
  DorisGrantsPage: () => <h1>Doris授权任务</h1>,
}));
vi.mock("../features/agents/ChatListPage", () => ({
  ChatListPage: () => <h1>聊天会话目录</h1>,
}));
vi.mock("../features/agents/AgentsPage", () => ({
  AgentsPage: () => <h1>Agent 管理目录</h1>,
}));
vi.mock("../features/agents/AgentEditPage", () => ({
  AgentEditPage: () => <h1>Agent 管理编辑</h1>,
}));
vi.mock("../features/schedules/SchedulePages", () => ({
  ScheduleCreatePage: () => <h1>计划创建任务</h1>,
  ScheduleDetailPage: () => <h1>计划只读详情</h1>,
  ScheduleEditPage: () => <h1>计划编辑任务</h1>,
}));
vi.mock("../features/resources/ResourcePages", () => ({
  ResourceCreatePage: ({ kind }: { kind: string }) => <h1>{kind}创建任务</h1>,
  ResourceDetailPage: ({ kind }: { kind: string }) => <h1>{kind}只读详情</h1>,
  ResourceEditPage: ({ kind }: { kind: string }) => <h1>{kind}编辑任务</h1>,
}));
vi.mock("../features/resources/ResourcesPage", () => ({
  ResourcesPage: ({ kind }: { kind: string }) => <h1>{kind}目录</h1>,
}));
vi.mock("../features/kafka-triggers", () => ({
  TriggersPage: () => <h1>Kafka触发器目录</h1>,
  TriggerCreatePage: () => <h1>Kafka触发器创建任务</h1>,
  TriggerDetailPage: () => <h1>Kafka触发器只读详情</h1>,
  TriggerEditPage: () => <h1>Kafka触发器编辑任务</h1>,
}));

const identity = {
  mfa_enabled: true,
  id: "route-operator",
  tenant_id: "route-test",
  username: "route-user",
  permissions: ["read"],
};

let refreshAvailable = true;
let sessionUser: typeof identity & {
  is_admin?: boolean;
  mfa_required?: boolean;
};

function authenticatedResponse() {
  return Response.json({
    access_token: "routing-test-token",
    token_type: "bearer",
    expires_in: 3600,
    session_expires_at: new Date(Date.now() + 172800000).toISOString(),
    csrf_token: "synthetic-csrf",
    user: sessionUser,
  });
}

beforeEach(() => {
  refreshAvailable = true;
  sessionUser = identity;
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
  sessionStorage.clear();
  api.setToken("routing-test-token");
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      if (String(input).endsWith("/auth/me/theme"))
        return Response.json({
          revision: 0,
          preferences: ThemeDefaults.preferences,
        });
      if (String(input).endsWith("/auth/setup"))
        return Response.json({ state: "complete", password_min_length: 15 });
      if (String(input).endsWith("/auth/csrf"))
        return Response.json({ csrf_token: "synthetic-csrf" });
      if (String(input).endsWith("/auth/refresh") && !refreshAvailable)
        return Response.json(
          { error: { code: "UNAUTHENTICATED", message: "请登录" } },
          { status: 401 },
        );
      if (
        String(input).endsWith("/auth/login") ||
        String(input).endsWith("/auth/refresh")
      )
        return authenticatedResponse();
      return Response.json(identity);
    }),
  );
});

afterEach(() => {
  cleanup();
  api.setToken(null);
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const routes: [string, string][] = [
  ["/settings/theme", "主题管理"],
  ["/policies/new", "策略创建任务"],
  ["/runs/new", "评估创建任务"],
  ["/connections/new", "连接创建任务"],
  ["/http-apis/new", "连接创建任务"],
  ["/http-apis/connection-a", "连接只读详情"],
  ["/http-apis/connection-a/edit", "连接编辑任务"],
  ["/connections/connection-a", "连接只读详情"],
  ["/connections/connection-a/edit", "连接编辑任务"],
  ["/connections/connection-a/doris-grants", "Doris授权任务"],
  ["/agents/agent-a/edit", "Agent 管理编辑"],
  ["/agents/manage", "Agent 管理目录"],
  ["/agent-cli", "Agent CLI 接入"],
  ["/schedules/new", "计划创建任务"],
  ["/schedules/schedule-a", "计划只读详情"],
  ["/schedules/schedule-a/edit", "计划编辑任务"],
  ["/kafka-triggers", "Kafka触发器目录"],
  ["/kafka-triggers/new", "Kafka触发器创建任务"],
  ["/kafka-triggers/trigger-a", "Kafka触发器只读详情"],
  ["/kafka-triggers/trigger-a/edit", "Kafka触发器编辑任务"],
  ...["model-connections", "mcp-connections", "skills"].flatMap(
    (kind): [string, string][] => [
      [`/${kind}`, `${kind}目录`],
      [`/${kind}/new`, `${kind}创建任务`],
      [`/${kind}/resource-a`, `${kind}只读详情`],
      [`/${kind}/resource-a/edit`, `${kind}编辑任务`],
    ],
  ),
];

it.each(routes)(
  "二级深链%s装配到对应任务，new不作为对象ID",
  async (path, title) => {
    const router = createMemoryRouter(applicationRoutes(), {
      initialEntries: [path],
    });
    render(<RouterProvider router={router} />);
    expect(
      await screen.findByRole("heading", { name: title }),
    ).toBeInTheDocument();
    expect(router.state.location.pathname).toBe(path);
    expect(
      screen.queryByRole("heading", { name: "页面不存在" }),
    ).not.toBeInTheDocument();
  },
);

it("独立 Kafka 消息地址转到触发器目录，侧栏移除独立入口", async () => {
  const router = createMemoryRouter(applicationRoutes(), {
    initialEntries: ["/messages"],
  });
  render(<RouterProvider router={router} />);
  expect(
    await screen.findByRole("heading", { name: "Kafka触发器目录" }),
  ).toBeInTheDocument();
  expect(router.state.location.pathname).toBe("/kafka-triggers");
  expect(
    screen.queryByRole("link", { name: "Kafka 消息" }),
  ).not.toBeInTheDocument();
});

it("按触发器进入 Kafka 消息日志，侧栏标记对应模块", async () => {
  const router = createMemoryRouter(applicationRoutes(), {
    initialEntries: ["/messages?trigger_id=trigger-a"],
  });
  render(<RouterProvider router={router} />);
  expect(
    await screen.findByRole("heading", { name: "Kafka 消息日志" }),
  ).toBeInTheDocument();
  expect(router.state.location.search).toBe("?trigger_id=trigger-a");
  expect(
    screen.getByRole("link", { name: "Kafka 消费触发器" }),
  ).toHaveAttribute("aria-current", "page");
});

it.each([
  {
    mode: "本地密码，账号未绑定",
    session: { ...identity, mfa_enabled: false, mfa_required: false },
  },
  {
    mode: "本地密码，账号已绑定",
    session: { ...identity, mfa_required: false },
  },
  {
    mode: "本地密码，管理员未绑定",
    session: {
      ...identity,
      is_admin: true,
      mfa_enabled: false,
      mfa_required: false,
    },
  },
])("$mode 登录后进入原编辑深链", async ({ session }) => {
  sessionUser = session;
  api.setToken(null);
  refreshAvailable = false;
  const path = "/schedules/schedule-a/edit?returnTo=%2Fschedules%3Fpage%3D3";
  const router = createMemoryRouter(applicationRoutes(), {
    initialEntries: [path],
  });
  render(<RouterProvider router={router} />);
  const user = userEvent.setup();
  await screen.findByRole("heading", { name: "登录管理台" });
  await user.type(screen.getByLabelText("用户名"), "route-user");
  await user.type(screen.getByLabelText("密码"), "synthetic-password");
  await user.click(screen.getByRole("button", { name: "登录工作空间" }));
  expect(
    await screen.findByRole("heading", { name: "计划编辑任务" }),
  ).toBeInTheDocument();
  expect(router.state.location.pathname + router.state.location.search).toBe(
    path,
  );
});

it.each([
  { role: "管理员", isAdmin: true },
  { role: "普通账号", isAdmin: false },
])(
  "非本地环境的$role须完成第二因素验证后才能进入业务深链",
  async ({ isAdmin }) => {
    api.setToken(null);
    refreshAvailable = false;
    sessionUser = { ...identity, is_admin: isAdmin, mfa_required: true };
    const challenge = "synthetic-route-login-challenge";
    const fallback = globalThis.fetch;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: string, options?: RequestInit) => {
        if (input.endsWith("/auth/login"))
          return Response.json({
            next_step: "mfa",
            challenge_token: challenge,
            expires_at: new Date(Date.now() + 300000).toISOString(),
          });
        if (input.endsWith("/auth/mfa/verify")) {
          expect(JSON.parse(String(options?.body))).toEqual({
            challenge_token: challenge,
            code: "123456",
          });
          return authenticatedResponse();
        }
        return fallback(input, options);
      }),
    );
    const path = "/schedules/schedule-a/edit?returnTo=%2Fschedules%3Fpage%3D3";
    const router = createMemoryRouter(applicationRoutes(), {
      initialEntries: [path],
    });
    render(<RouterProvider router={router} />);
    const user = userEvent.setup();
    await user.type(
      await screen.findByLabelText("用户名"),
      sessionUser.username,
    );
    await user.type(screen.getByLabelText("密码"), "synthetic-password");
    await user.click(screen.getByRole("button", { name: "登录工作空间" }));
    await screen.findByRole("heading", { name: "验证第二因子" });
    expect(api.token).toBeNull();
    expect(
      screen.queryByRole("heading", { name: "计划编辑任务" }),
    ).not.toBeInTheDocument();
    await user.type(screen.getByLabelText("动态码"), "123456");
    await user.click(screen.getByRole("button", { name: "完成验证" }));
    expect(
      await screen.findByRole("heading", { name: "计划编辑任务" }),
    ).toBeInTheDocument();
    expect(router.state.location.pathname + router.state.location.search).toBe(
      path,
    );
  },
);

it("已绑定账号在本地改密只需密码，主动解绑仍需验原动态码", async () => {
  sessionUser = { ...identity, mfa_required: false };
  const router = createMemoryRouter(applicationRoutes(), {
    initialEntries: ["/settings/security"],
  });
  render(<RouterProvider router={router} />);
  await screen.findByLabelText("新密码");
  expect(screen.queryByLabelText("动态码")).not.toBeInTheDocument();
  await userEvent.setup().click(screen.getByRole("tab", { name: "MFA" }));
  expect(screen.getByLabelText("动态码")).toBeRequired();
  expect(screen.getByLabelText("MFA 操作当前密码")).toBeRequired();
});

it("管理员从改密页绑定新验证器，保存恢复码后改密需要当前密码和 MFA", async () => {
  sessionUser = {
    ...identity,
    is_admin: true,
    mfa_enabled: false,
    mfa_required: false,
  };
  const fallback = globalThis.fetch;
  const calls: [string, unknown][] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      if (input.endsWith("/mfa/enroll")) {
        calls.push(["enroll", JSON.parse(String(options?.body))]);
        return Response.json({
          enrollment_id: "new-enrollment",
          secret: "synthetic-secret",
          otpauth_uri: "otpauth://totp/synthetic",
          expires_at: new Date(Date.now() + 300000).toISOString(),
        });
      }
      if (input.endsWith("/mfa/confirm")) {
        calls.push(["confirm", JSON.parse(String(options?.body))]);
        sessionUser = { ...sessionUser, mfa_enabled: true };
        const session = await (await fallback("/auth/refresh")).json();
        return Response.json({
          ...session,
          recovery_codes: ["synthetic-recovery-code"],
        });
      }
      if (input.endsWith("/auth/password")) {
        calls.push(["password", JSON.parse(String(options?.body))]);
        return Response.json({ completed: true });
      }
      return fallback(input, options);
    }),
  );
  render(
    <RouterProvider
      router={createMemoryRouter(applicationRoutes(), {
        initialEntries: ["/settings/security"],
      })}
    />,
  );
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole("button", { name: "前往绑定验证器" }),
  );
  expect(screen.queryByLabelText("新密码")).not.toBeInTheDocument();
  expect(screen.queryByLabelText("MFA 操作当前密码")).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "开始绑定验证器" }));
  expect(await screen.findByLabelText("绑定动态码")).toBeRequired();
  await user.type(screen.getByLabelText("绑定动态码"), "123456");
  await user.click(screen.getByRole("button", { name: "验证并启用 MFA" }));
  expect(
    await screen.findByText("synthetic-recovery-code"),
  ).toBeInTheDocument();
  await user.click(
    screen.getByRole("button", { name: "已安全保存，进入管理台" }),
  );
  expect(await screen.findByLabelText("当前密码")).toBeRequired();
  expect(screen.getByLabelText("动态码")).toBeRequired();
  expect(screen.queryByText("synthetic-recovery-code")).not.toBeInTheDocument();
  await user.type(
    screen.getByLabelText("当前密码"),
    "synthetic-current-password",
  );
  await user.type(screen.getByLabelText("新密码"), "synthetic-next-password");
  await user.click(
    screen.getByRole("button", { name: "修改密码并退出旧会话" }),
  );
  expect(calls.map(([path]) => path)).toEqual(["enroll", "confirm"]);
  await user.type(screen.getByLabelText("动态码"), "654321");
  await user.click(
    screen.getByRole("button", { name: "修改密码并退出旧会话" }),
  );
  await vi.waitFor(() =>
    expect(calls).toEqual([
      ["enroll", {}],
      ["confirm", { enrollment_id: "new-enrollment", code: "123456" }],
      [
        "password",
        {
          current_password: "synthetic-current-password",
          new_password: "synthetic-next-password",
          code: "654321",
        },
      ],
    ]),
  );
});

it("已绑定验证器的管理员关闭 MFA 须输入当前密码和原验证器动态码", async () => {
  sessionUser = { ...identity, is_admin: true, mfa_required: false };
  const fallback = globalThis.fetch;
  const bodies: unknown[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      if (input.endsWith("/mfa/disable")) {
        bodies.push(JSON.parse(String(options?.body)));
        sessionUser = { ...sessionUser, mfa_enabled: false };
        return fallback("/auth/refresh");
      }
      return fallback(input, options);
    }),
  );
  render(
    <RouterProvider
      router={createMemoryRouter(applicationRoutes(), {
        initialEntries: ["/settings/security"],
      })}
    />,
  );
  const user = userEvent.setup();
  await user.click(await screen.findByRole("tab", { name: "MFA" }));
  expect(screen.getByRole("link", { name: "恢复 MFA" })).toHaveAttribute(
    "href",
    "/recover-mfa",
  );
  expect(screen.getByLabelText("MFA 操作当前密码")).toBeRequired();
  const originalCode = screen.getByRole("textbox", {
    name: "动态码",
  });
  expect(originalCode).toBeRequired();
  await user.type(
    screen.getByLabelText("MFA 操作当前密码"),
    "synthetic-current-password",
  );
  await user.click(screen.getByRole("button", { name: "关闭 MFA" }));
  expect(bodies).toEqual([]);
  await user.type(originalCode, "123456");
  await user.click(screen.getByRole("button", { name: "关闭 MFA" }));
  await screen.findByRole("button", { name: "开始绑定验证器" });
  expect(bodies).toEqual([
    { password: "synthetic-current-password", code: "123456" },
  ]);
});

it("未完成第二因素的受限会话只能绑定验证器，不能挂载深链业务页", async () => {
  const calls: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      calls.push(String(input));
      if (String(input).endsWith("/csrf"))
        return Response.json({ csrf_token: "isolated-csrf" });
      if (String(input).endsWith("/refresh"))
        return Response.json({
          access_token: "isolated-enrollment-access",
          token_type: "bearer",
          expires_in: 300,
          session_expires_at: new Date(Date.now() + 300000).toISOString(),
          user: { ...identity, permissions: [], mfa_enabled: false },
        });
      throw new Error("受限会话不应读取业务接口");
    }),
  );
  const router = createMemoryRouter(applicationRoutes(), {
    initialEntries: ["/policies/new"],
  });
  render(<RouterProvider router={router} />);
  await screen.findByRole("heading", { name: "完成第二因素验证" });
  expect(
    screen.queryByRole("heading", { name: "策略创建任务" }),
  ).not.toBeInTheDocument();
  expect(
    calls.every((path) => path.endsWith("/csrf") || path.endsWith("/refresh")),
  ).toBe(true);
});
