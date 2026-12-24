/** 触发器页面按实例绑定单一Workflow，验证目录类别、保存、未知结果和WS调用说明。 */
import { beforeEach, afterEach, it, expect, vi } from "vitest";
import {
  render,
  screen,
  fireEvent,
  waitFor,
  cleanup,
} from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { ToastProvider } from "../../components/Toast";
import { chooseSelect } from "../../test-support/select";
import {
  WorkflowTriggersPage,
  WorkflowTriggerCreatePage,
  WorkflowTriggerDetailPage,
} from "./TriggerPages";
import { navigation } from "../../app/navigation";
let manage = true;
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "u", tenant_id: "t" },
    can: (permission: string) => permission === "read" || manage,
  }),
}));
const view = {
  id: "trigger-one",
  kind: "HTTP",
  name: "订单事件入口",
  description: "触发校验流程",
  policy_id: "policy-one",
  policy_name: "订单 Workflow",
  application_id: "app-one",
  application_name: "业务系统",
  enabled: false,
  revision: 1,
  endpoint: "/rpc-api/platform/workflow-triggers/trigger-one/invoke",
  created_at: "2026-12-04T00:00:00Z",
  updated_at: "2026-12-04T00:00:00Z",
};
let calls: { path: string; method: string; body?: Record<string, unknown> }[];
let unknownFirst = false;
let unknownEditFirst = false;
let saved = view;
beforeEach(() => {
  manage = true;
  calls = [];
  unknownFirst = false;
  unknownEditFirst = false;
  saved = { ...view };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      const path = String(input).replace("/admin/platform", "");
      const method = options?.method ?? "GET";
      const body = options?.body ? JSON.parse(String(options.body)) : undefined;
      calls.push({ path, method, body });
      if (path.startsWith("/policies?"))
        return Response.json({
          items: [{ id: "policy-one", name: "订单 Workflow" }],
          total: 1,
        });
      if (path.startsWith("/applications?"))
        return Response.json({
          items: [{ id: "app-one", name: "业务系统", enabled: true }],
          total: 1,
        });
      if (path === "/workflow-triggers" && method === "POST") {
        if (unknownFirst) {
          unknownFirst = false;
          throw new TypeError("连接中断");
        }
        saved = { ...view, ...body };
        return Response.json(saved);
      }
      if (path === "/workflow-triggers/trigger-one" && method === "PATCH") {
        saved = {
          ...view,
          ...body,
          name: String(body?.name ?? "").trim(),
          revision: view.revision + 1,
        };
        if (unknownEditFirst) {
          unknownEditFirst = false;
          throw new TypeError("连接中断");
        }
        return Response.json(saved);
      }
      if (path.startsWith("/workflow-triggers?"))
        return Response.json({ items: [saved], total: 1 });
      if (path.includes("/runs?"))
        return Response.json({ items: [], total: 0 });
      if (path === "/workflow-triggers/trigger-one")
        return Response.json(saved);
      throw new Error(`未声明请求 ${path}`);
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
function mount(path: string, kind: "HTTP" | "WEBSOCKET" = "HTTP") {
  const base = kind === "HTTP" ? "/http-triggers" : "/websocket-triggers";
  const router = createMemoryRouter(
    [
      { path: base, element: <WorkflowTriggersPage kind={kind} /> },
      {
        path: `${base}/new`,
        element: <WorkflowTriggerCreatePage kind={kind} />,
      },
      {
        path: `${base}/:id`,
        element: <WorkflowTriggerDetailPage kind={kind} />,
      },
    ],
    { initialEntries: [path] },
  );
  render(
    <ToastProvider>
      <RouterProvider router={router} />
    </ToastProvider>,
  );
  return router;
}
it("自动化任务在主导航，高级触发器分组与顺序固定", () => {
  expect(navigation.map((group) => group.title).slice(0, 5)).toEqual([
    "工作空间",
    "工作流管理",
    "任务与触发器管理",
    "结果投递与通知",
    "连接与资源",
  ]);
  expect(
    navigation
      .find((group) => group.title === "任务与触发器管理")
      ?.items.map((item) => item.title),
  ).toEqual(["Kafka 消费触发器", "HTTP API 触发器", "WebSocket 触发器"]);
  expect(
    navigation[0].items.find((item) => item.path === "/schedules")?.title,
  ).toBe("自动化任务");
  expect(
    navigation[0].items.some((item) => item.path === "/kafka-triggers"),
  ).toBe(false);
});
it("HTTP目录使用服务端类别过滤并链接固定Workflow", async () => {
  mount("/http-triggers");
  expect(
    await screen.findByRole("link", { name: "订单事件入口" }),
  ).toHaveAttribute("href", "/http-triggers/trigger-one");
  expect(screen.getByRole("link", { name: "订单 Workflow" })).toHaveAttribute(
    "href",
    "/policies/policy-one",
  );
  expect(calls.some((call) => call.path.includes("kind=HTTP"))).toBe(true);
});
it("创建实例只提交一个Workflow、应用和稳定创建标识", async () => {
  const router = mount("/http-triggers/new");
  fireEvent.change(screen.getByLabelText("实例名称"), {
    target: { value: "新入口" },
  });
  await chooseSelect("关联 Workflow", "订单 Workflow");
  await chooseSelect("接入应用", "业务系统");
  fireEvent.click(screen.getByRole("button", { name: "保存触发器" }));
  await waitFor(() =>
    expect(router.state.location.pathname).toBe("/http-triggers/trigger-one"),
  );
  const body = calls.find((call) => call.method === "POST")?.body;
  expect(body).toMatchObject({
    kind: "HTTP",
    policy_id: "policy-one",
    application_id: "app-one",
    name: "新入口",
    enabled: false,
  });
  expect(body?.operation_id).toEqual(expect.any(String));
  expect(body).not.toHaveProperty("script");
  expect(body).not.toHaveProperty("credential");
});
it("创建结果未知时保留原operation_id和命令，核验不会产生另一份配置", async () => {
  unknownFirst = true;
  const router = mount("/http-triggers/new");
  fireEvent.change(screen.getByLabelText("实例名称"), {
    target: { value: "原入口" },
  });
  await chooseSelect("关联 Workflow", "订单 Workflow");
  await chooseSelect("接入应用", "业务系统");
  fireEvent.click(screen.getByRole("button", { name: "保存触发器" }));
  await screen.findByText(/上次保存结果待核验/);
  expect(screen.getByLabelText("实例名称")).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "核验保存结果" }));
  await waitFor(() =>
    expect(router.state.location.pathname).toBe("/http-triggers/trigger-one"),
  );
  const writes = calls.filter((call) => call.method === "POST");
  expect(writes).toHaveLength(2);
  expect(writes[0].body).toEqual(writes[1].body);
});
it("编辑结果未知后按名称 trim 核验，响应丢失不会卡死", async () => {
  unknownEditFirst = true;
  mount("/http-triggers/trigger-one");
  await screen.findByLabelText("实例名称");
  fireEvent.change(screen.getByLabelText("实例名称"), {
    target: { value: "  更新后的入口  " },
  });
  fireEvent.click(screen.getByRole("button", { name: "保存触发器" }));
  await screen.findByText(/上次保存结果待核验/);
  fireEvent.click(screen.getByRole("button", { name: "核验保存结果" }));
  await waitFor(() =>
    expect(screen.queryByText(/上次保存结果待核验/)).not.toBeInTheDocument(),
  );
  expect(calls.filter((call) => call.method === "PATCH")).toHaveLength(1);
  expect(calls.find((call) => call.method === "PATCH")?.body?.name).toBe(
    "更新后的入口",
  );
  expect(screen.getByText("更新后的入口")).toBeInTheDocument();
});
it("WS详情提供入站认证帧和执行回执说明，固定引用不可改成另一个Workflow", async () => {
  saved = {
    ...view,
    kind: "WEBSOCKET",
    endpoint: "/rpc-api/platform/workflow-triggers/trigger-one/ws",
  };
  mount("/websocket-triggers/trigger-one", "WEBSOCKET");
  await screen.findByText(/连接后先发送认证帧/);
  expect(
    screen.queryByRole("combobox", { name: "关联 Workflow" }),
  ).not.toBeInTheDocument();
  expect(screen.getByText(/不在 URL 中传递凭据/)).toBeInTheDocument();
});
it("只读身份可查看实例，没有创建或修改入口", async () => {
  manage = false;
  mount("/http-triggers");
  await screen.findByRole("link", { name: "订单事件入口" });
  expect(
    screen.queryByRole("link", { name: "新建触发器" }),
  ).not.toBeInTheDocument();
});
