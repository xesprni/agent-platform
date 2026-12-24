/** 触发器交互验证显式起点、固定订阅、CAS 以及写入后的只读恢复。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { chooseSelect, findSelectOption } from "../../test-support/select";
import { TriggerEditor } from "./TriggerEditor";
import { TriggerStateToggle } from "./TriggerStateToggle";
import { TriggerCreatePage } from "./TriggerPages";
import { TriggersPage } from "./TriggersPage";
import { SubscriptionSettings } from "./SubscriptionSettings";
import type { KafkaTrigger } from "./types";

const auth = vi.hoisted(() => ({ permissions: ["read", "edit", "execute"] }));
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "operator", tenant_id: "tenant" },
    can: (permission: string) => auth.permissions.includes(permission),
  }),
}));
const fixture: KafkaTrigger = {
  id: "trigger-a",
  name: "消费触发器",
  subscription_id: "subscription-a",
  connection_id: "kafka-a",
  connection_name: "风险 Kafka",
  connection_revision: 3,
  topic: "workflow-events",
  policy_id: "policy-a",
  policy_name: "交易策略",
  scenario: "payment",
  enabled: false,
  consumed_messages: 1234,
  runtime_status: "STOPPED",
  revision: 4,
  service_identity_id: "service-a",
  initial_position: "EARLIEST",
  created_at: "2026-10-28T00:00:00Z",
};
let writes: { url: string; body: Record<string, unknown> }[];
let reads: string[];
let existingSubscription: boolean;
let failRead: boolean;
let unknownWrite: boolean;
let current: KafkaTrigger;
let directSource: Record<string, unknown>;
let directRoutes: KafkaTrigger[];
let subscriptionVersion: number;
let subscriptionConnectionRevision: number;
let subscriptionEnabledTriggers: number;
let failSubscriptionRead: boolean;
function subscriptionResponse() {
  return {
    id: "subscription-a",
    connection_id: "kafka-a",
    connection_name: "风险 Kafka",
    connection_revision: subscriptionConnectionRevision,
    topic: "workflow-events",
    source_id: "source-a",
    consumer_group: "group-a",
    initial_position: "LATEST",
    revision: subscriptionVersion,
    initialized_partitions: 2,
    enabled_triggers: subscriptionEnabledTriggers,
    created_at: fixture.created_at,
  };
}
beforeEach(() => {
  writes = [];
  reads = [];
  existingSubscription = false;
  failRead = false;
  unknownWrite = false;
  current = { ...fixture };
  directRoutes = [current];
  directSource = {
    subscription_id: "subscription-a",
    subscription_revision: 1,
    connection_id: "kafka-a",
    connection_revision: 3,
    bootstrap_servers: ["broker:9092"],
    security_protocol: "PLAINTEXT",
    sasl_mechanism: "PLAIN",
    topic: fixture.topic,
    consumer_group: "workflow-consumer",
    initial_position: "EARLIEST",
    authentication_configured: false,
    enabled_routes: 0,
    has_consumed: false,
  };
  subscriptionVersion = 1;
  subscriptionConnectionRevision = 5;
  subscriptionEnabledTriggers = 1;
  failSubscriptionRead = false;
  auth.permissions = ["read", "edit", "execute"];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (["POST", "PATCH"].includes(init?.method ?? "")) {
        const body: Record<string, unknown> = JSON.parse(String(init?.body));
        writes.push({ url, body });
        if (
          url.endsWith("/kafka/direct-topics") ||
          url.includes("/kafka/direct-topics/routes/")
        ) {
          const connection = body.connection as Record<string, unknown>;
          const routes = (body.routes ?? [body.route]) as Record<
            string,
            unknown
          >[];
          directRoutes = routes.map((route, index) => ({
            ...current,
            ...route,
            id: index === 0 ? "trigger-a" : `trigger-${index}`,
            revision: current.revision + 1,
            message_schema: body.message_schema ?? null,
          })) as KafkaTrigger[];
          current = directRoutes[0];
          directSource = {
            ...directSource,
            connection_id: body.operation_id,
            bootstrap_servers: connection.bootstrap_servers,
            security_protocol: connection.security_protocol,
            sasl_mechanism: connection.sasl_mechanism,
            topic: body.topic,
            consumer_group: body.consumer_group,
            authentication_configured: Boolean(connection.credential),
            initial_position:
              body.initial_position ?? directSource.initial_position,
          };
          if (unknownWrite) throw new TypeError("fetch failed");
          return Response.json({ source: directSource, routes: directRoutes });
        }
        if (url.endsWith("/kafka/routing-preview"))
          return Response.json({
            valid_json: true,
            schema_valid: true,
            diagnostic: null,
            routes: [
              { name: "消费触发器", policy_id: "policy-a", matched: true },
            ],
          });
        if (url.endsWith("/kafka/topic-routes")) {
          const routes = body.routes as Record<string, unknown>[];
          const items = routes.map((route, index) => ({
            ...fixture,
            ...route,
            id: `trigger-${index}`,
            revision: 1,
          }));
          current = items[0] as KafkaTrigger;
          if (unknownWrite) throw new TypeError("fetch failed");
          return Response.json({ items, total: items.length });
        }
        if (url.includes("/kafka/subscriptions/")) {
          subscriptionVersion += 1;
          subscriptionConnectionRevision = Number(body.connection_revision);
          return Response.json(subscriptionResponse());
        }
        current = { ...current, ...body, revision: current.revision + 1 };
        if (unknownWrite) throw new TypeError("fetch failed");
        return Response.json(current);
      }
      reads.push(url);
      if (url.includes("/kafka/direct-topics/operations/"))
        return Response.json({ source: directSource, routes: directRoutes });
      if (url.includes("/kafka/subscriptions/") && url.endsWith("/connection"))
        return Response.json(directSource);
      if (url.includes("/kafka/subscriptions?")) {
        if (failSubscriptionRead) throw new TypeError("fetch failed");
        return Response.json({
          items: existingSubscription ? [subscriptionResponse()] : [],
          total: existingSubscription ? 1 : 0,
        });
      }
      if (url.includes("/connections?"))
        return Response.json({
          items: [
            {
              id: "kafka-a",
              name: "风险 Kafka",
              kind: "kafka",
              revision: 3,
              enabled: true,
            },
            { id: "mysql-a", name: "业务 MySQL", kind: "sql", revision: 1 },
          ],
          total: 2,
        });
      if (url.includes("/policies?"))
        return Response.json({
          items: [
            { id: "policy-a", name: "交易策略", active_version: 2 },
            { id: "policy-b", name: "充值流程", active_version: 1 },
            { id: "policy-draft", name: "未发布策略", active_version: null },
          ],
          total: 2,
        });
      if (url.startsWith("/admin/platform/policies/"))
        return Response.json({ id: "policy-a", name: "交易策略" });
      if (url.includes("/kafka/triggers?"))
        return Response.json({ items: [current], total: 1 });
      if (url.endsWith("/kafka/triggers/trigger-a")) {
        if (failRead) throw new TypeError("fetch failed");
        return Response.json(current);
      }
      throw new Error(`未处理读取 ${url}`);
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
function editor(editing?: KafkaTrigger) {
  const completed = vi.fn();
  render(
    <TriggerEditor
      editing={editing}
      canEnable
      onDirtyChange={vi.fn()}
      onComplete={completed}
      renderLayout={({ children, footer }) => (
        <>
          {children}
          {footer}
        </>
      )}
    />,
  );
  return completed;
}
async function fill() {
  fireEvent.change(screen.getByLabelText("路由名称"), {
    target: { value: "消费触发器" },
  });
  fireEvent.change(screen.getByLabelText("Kafka Broker 地址"), {
    target: { value: "broker:9092" },
  });
  fireEvent.change(screen.getByLabelText("消费组"), {
    target: { value: "workflow-consumer" },
  });
  fireEvent.change(screen.getByLabelText("Topic"), {
    target: { value: "workflow-events" },
  });
  fireEvent.click(
    screen.getByRole("tab", { name: "Message路由策略与workflow" }),
  );
  await chooseSelect("关联 Workflow", "交易策略");
  fireEvent.click(screen.getByRole("tab", { name: "Topic连接信息" }));
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "保存触发器" }),
    ).not.toBeDisabled(),
  );
}
it("首次订阅必须明确选择消费起点，未选择不发 POST", async () => {
  editor();
  await fill();
  fireEvent.click(screen.getByRole("button", { name: "保存触发器" }));
  expect(
    await screen.findByText("首次订阅必须明确选择消费起点。"),
  ).toBeInTheDocument();
  expect(writes).toHaveLength(0);
  await chooseSelect("首次消费起点", "最早保留位置（包含历史消息）");
  fireEvent.click(screen.getByRole("button", { name: "保存触发器" }));
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(writes[0]).toEqual({
    url: "/admin/platform/kafka/direct-topics",
    body: {
      operation_id: expect.any(String),
      topic: "workflow-events",
      consumer_group: "workflow-consumer",
      connection: {
        bootstrap_servers: ["broker:9092"],
        security_protocol: "PLAINTEXT",
        sasl_mechanism: "PLAIN",
      },
      routes: [
        { name: "消费触发器", policy_id: "policy-a", routing_rule: null },
      ],
      message_schema: null,
      initial_position: "EARLIEST",
      enabled: false,
    },
  });
});
it("Topic 直接填写连接信息，不读取数据库连接目录", async () => {
  editor();
  expect(screen.getByLabelText("Kafka Broker 地址")).toBeInTheDocument();
  expect(screen.getByLabelText("消费组")).toBeInTheDocument();
  expect(screen.queryByRole("combobox", { name: "Kafka 数据源" })).toBeNull();
  fireEvent.click(
    screen.getByRole("tab", { name: "Message路由策略与workflow" }),
  );
  expect(
    await findSelectOption(
      "关联 Workflow",
      "未发布策略（未发布，可保存停用触发器）",
    ),
  ).not.toHaveAttribute("aria-disabled", "true");
  expect(reads.some((url) => url.includes("/connections?"))).toBe(false);
});
it("编辑直接加载已有 Topic 元数据，不回显密码，消费组保持固定", async () => {
  editor(fixture);
  expect(await screen.findByLabelText("消费组")).toHaveValue("workflow-consumer");
  expect(screen.getByLabelText("消费组")).toHaveAttribute("readonly");
  expect(screen.getByLabelText("Kafka Broker 地址")).toHaveValue("broker:9092");
  expect(screen.queryByRole("combobox", { name: "首次消费起点" })).toBeNull();
});
it("创建 POST 成功后读取失败，重试只 GET 并保留已保存回执", async () => {
  const completed = editor();
  await fill();
  await chooseSelect("首次消费起点", "最早保留位置（包含历史消息）");
  failRead = true;
  fireEvent.click(screen.getByRole("button", { name: "保存触发器" }));
  await screen.findByText(/操作已提交，但状态刷新失败/);
  expect(writes).toHaveLength(1);
  failRead = false;
  fireEvent.click(screen.getByRole("button", { name: "重新读取保存结果" }));
  await waitFor(() => expect(completed).toHaveBeenCalledWith("trigger-a"));
  expect(writes).toHaveLength(1);
});
it("网络结果未知后仅查询精确绑定核验，不再次创建", async () => {
  const completed = editor();
  await fill();
  await chooseSelect("首次消费起点", "最早保留位置（包含历史消息）");
  unknownWrite = true;
  fireEvent.click(screen.getByRole("button", { name: "保存触发器" }));
  await screen.findByText(/本次保存结果未知/);
  expect(screen.getByLabelText("路由名称")).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "核验保存结果" }));
  await waitFor(() => expect(completed).toHaveBeenCalledWith("trigger-a"));
  expect(writes).toHaveLength(1);
  expect(
    reads.some((url) => url.includes("/kafka/direct-topics/operations/")),
  ).toBe(true);
});
it("编辑携带 expected_revision，且不通过编辑请求改变启用状态", async () => {
  existingSubscription = true;
  const completed = editor(fixture);
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "保存触发器" }),
    ).not.toBeDisabled(),
  );
  fireEvent.change(screen.getByLabelText("路由名称"), {
    target: { value: "新的触发器名称" },
  });
  fireEvent.click(screen.getByRole("button", { name: "保存触发器" }));
  await waitFor(() => expect(completed).toHaveBeenCalled());
  expect(writes[0].url).toBe(
    "/admin/platform/kafka/direct-topics/routes/trigger-a",
  );
  expect(writes[0].body.expected_route_revision).toBe(4);
  expect(writes[0].body.expected_subscription_revision).toBe(1);
  expect(writes[0].body).not.toHaveProperty("enabled");
});
it("启停 CAS 成功但刷新失败，随后只重读而不重复 POST", async () => {
  const reload = vi
    .fn()
    .mockRejectedValueOnce(new Error("刷新失败"))
    .mockResolvedValue(undefined);
  render(
    <TriggerStateToggle trigger={fixture} canEdit canExecute reload={reload} />,
  );
  fireEvent.click(screen.getByRole("switch", { name: "消费触发器启用状态" }));
  expect(writes).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: "确认启用" }));
  await screen.findByText(/操作已提交，但状态刷新失败/);
  expect(writes[0].body).toEqual({ expected_revision: 4, enabled: true });
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  fireEvent.click(screen.getByRole("button", { name: "重新读取状态" }));
  await waitFor(() => expect(reload).toHaveBeenCalledTimes(2));
  expect(writes).toHaveLength(1);
});
it("无执行权限不能创建触发器或启用停用中的触发器", async () => {
  auth.permissions = ["read", "edit"];
  const router = createMemoryRouter(
    [{ path: "/kafka-triggers/new", element: <TriggerCreatePage /> }],
    { initialEntries: ["/kafka-triggers/new"] },
  );
  render(<RouterProvider router={router} />);
  expect(
    await screen.findByText(/当前身份无保存触发器的权限/),
  ).toBeInTheDocument();
  expect(reads).toHaveLength(0);
  cleanup();
  render(
    <TriggerStateToggle
      trigger={fixture}
      canEdit
      canExecute={false}
      reload={vi.fn()}
    />,
  );
  expect(screen.getByRole("switch")).toBeDisabled();
});
it("目录筛选与真实分页保持 URL 条件，并可进入绑定消息", async () => {
  const router = createMemoryRouter(
    [{ path: "/kafka-triggers", element: <TriggersPage /> }],
    {
      initialEntries: [
        "/kafka-triggers?policy_id=policy-a&enabled=false&topic=workflow-events",
      ],
    },
  );
  render(<RouterProvider router={router} />);
  await screen.findByRole("link", { name: "workflow-events" });
  const query = reads.find((url) => url.includes("/kafka/triggers?"));
  expect(query).not.toContain("policy_id=");
  expect(query).not.toContain("enabled=");
  expect(query).toContain("topic=workflow-events");
  expect(screen.getByRole("link", { name: "消息 Log" })).toHaveAttribute(
    "href",
    expect.stringContaining("trigger_id=trigger-a"),
  );
  await chooseSelect("每页条数", "50 条/页");
  await waitFor(() =>
    expect(
      reads.some((url) => url.includes("/kafka/triggers?limit=50&offset=0")),
    ).toBe(true),
  );
});

it("共享订阅仍有启用触发器时，表单和直接提交都不能切换修订", async () => {
  existingSubscription = true;
  const router = createMemoryRouter(
    [
      {
        path: "/subscription",
        element: <SubscriptionSettings trigger={fixture} canEdit />,
      },
    ],
    { initialEntries: ["/subscription"] },
  );
  render(<RouterProvider router={router} />);
  const input = await screen.findByLabelText("新的固定连接修订");
  expect(input).toBeDisabled();
  expect(screen.getByRole("button", { name: "保存共享修订" })).toBeDisabled();
  const form = input.closest("form");
  if (!form) throw new Error("订阅修订表单不存在");
  fireEvent.submit(form);
  expect(writes).toHaveLength(0);
});

it("共享订阅切换使用 CAS，保留来源、消费组和已初始化分区", async () => {
  existingSubscription = true;
  subscriptionEnabledTriggers = 0;
  const router = createMemoryRouter(
    [
      {
        path: "/subscription",
        element: <SubscriptionSettings trigger={fixture} canEdit />,
      },
    ],
    { initialEntries: ["/subscription"] },
  );
  render(<RouterProvider router={router} />);
  const input = await screen.findByLabelText("新的固定连接修订");
  fireEvent.change(input, { target: { value: "6" } });
  fireEvent.click(screen.getByRole("button", { name: "保存共享修订" }));
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(writes[0]).toEqual({
    url: "/admin/platform/kafka/subscriptions/subscription-a",
    body: { expected_revision: 1, connection_revision: 6 },
  });
  await waitFor(() =>
    expect(screen.getByLabelText("新的固定连接修订")).toHaveValue(6),
  );
  expect(screen.getByText("source-a")).toBeInTheDocument();
  expect(screen.getByText("group-a")).toBeInTheDocument();
  expect(screen.getByText("2")).toBeInTheDocument();
});

it("目录展示八列、真实计数，启用后操作切换为停止并保留 Topic 搜索", async () => {
  const router = createMemoryRouter(
    [{ path: "/kafka-triggers", element: <TriggersPage /> }],
    { initialEntries: ["/kafka-triggers"] },
  );
  render(<RouterProvider router={router} />);
  await screen.findByRole("link", { name: "workflow-events" });
  for (const name of [
    "Kafka Topic",
    "连接信息",
    "启用状态",
    "运行状态",
    "消费消息数",
    "消费策略",
    "创建时间",
    "操作",
  ])
    expect(screen.getByRole("columnheader", { name })).toBeInTheDocument();
  expect(screen.getByText("1,234")).toBeInTheDocument();
  expect(screen.getByText("已停止")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /^启用 / }));
  expect(writes).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  expect(writes).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: /^启用 / }));
  fireEvent.click(screen.getByRole("button", { name: "确认启用" }));
  await screen.findByRole("button", { name: /^停止 / });
  expect(writes).toHaveLength(1);
  expect(writes[0].body).toEqual({ expected_revision: 4, enabled: true });
  fireEvent.click(screen.getByRole("button", { name: /^停止 / }));
  fireEvent.click(screen.getByRole("button", { name: "确认停止" }));
  await screen.findByRole("button", { name: /^启用 / });
  expect(writes[1].body).toEqual({ expected_revision: 5, enabled: false });
  fireEvent.change(screen.getByLabelText("Kafka Topic"), {
    target: { value: "other-topic" },
  });
  fireEvent.click(screen.getByRole("button", { name: "搜索" }));
  await waitFor(() =>
    expect(reads.some((url) => url.includes("topic=other-topic"))).toBe(true),
  );
  fireEvent.click(screen.getByRole("button", { name: "重置" }));
  await waitFor(() =>
    expect(router.state.location.search).not.toContain("topic="),
  );
  expect(screen.getByRole("link", { name: "消息 Log" })).toHaveAttribute(
    "href",
    expect.stringContaining("trigger_id=trigger-a"),
  );
});

it("三个 Tab 分离 Topic、路由和调试，切换保留草稿，预览不保存触发器", async () => {
  editor();
  expect(screen.getByRole("tabpanel", { name: "Topic连接信息" })).toBeVisible();
  expect(screen.queryByRole("combobox", { name: "关联 Workflow" })).toBeNull();
  await fill();
  fireEvent.click(
    screen.getByRole("tab", { name: "Message路由策略与workflow" }),
  );
  fireEvent.click(screen.getByRole("switch", { name: "按消息字段匹配" }));
  fireEvent.change(screen.getByLabelText("字段路径 1"), {
    target: { value: "/data/event_type" },
  });
  fireEvent.change(screen.getByLabelText("比较值 1"), {
    target: { value: "approval" },
  });
  fireEvent.click(screen.getByRole("tab", { name: "消息 Schema 与路由调试" }));
  fireEvent.click(screen.getByRole("button", { name: "预览路由" }));
  expect(await screen.findByText("命中", { exact: true })).toBeInTheDocument();
  expect(writes).toHaveLength(1);
  expect(writes[0].url).toBe("/admin/platform/kafka/routing-preview");
  expect(writes[0].body.routes).toEqual([
    {
      name: "消费触发器",
      policy_id: "policy-a",
      routing_rule: {
        mode: "ALL",
        conditions: [
          { pointer: "/data/event_type", operator: "EQ", value: "approval" },
        ],
      },
    },
  ]);
  fireEvent.click(screen.getByRole("tab", { name: "Topic连接信息" }));
  expect(screen.getByLabelText("Topic")).toHaveValue("workflow-events");
  fireEvent.click(
    screen.getByRole("tab", { name: "Message路由策略与workflow" }),
  );
  expect(screen.getByLabelText("字段路径 1")).toHaveValue("/data/event_type");
});

it("多规则只提交一次原子 Topic 路由请求，分别绑定不同 Workflow", async () => {
  editor();
  await fill();
  await chooseSelect("首次消费起点", "最早保留位置（包含历史消息）");
  fireEvent.click(
    screen.getByRole("tab", { name: "Message路由策略与workflow" }),
  );
  fireEvent.click(screen.getByRole("button", { name: "添加路由规则" }));
  const second = screen.getByRole("region", { name: "路由规则 2" });
  fireEvent.change(within(second).getByLabelText("路由名称 2"), {
    target: { value: "充值路由" },
  });
  fireEvent.click(
    within(second).getByRole("combobox", { name: "关联 Workflow" }),
  );
  fireEvent.click(await screen.findByRole("option", { name: "充值流程" }));
  fireEvent.click(screen.getByRole("button", { name: "保存触发器" }));
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(writes[0].url).toBe("/admin/platform/kafka/direct-topics");
  const routes = writes[0].body.routes as {
    policy_id: string;
    topic: string;
  }[];
  expect(routes.map((route) => route.policy_id)).toEqual([
    "policy-a",
    "policy-b",
  ]);
  expect(writes[0].body.topic).toBe("workflow-events");
});

it("直接配置 SASL_SSL 认证，密码作为写入字段提交且保存后清空", async () => {
  const completed = editor();
  await fill();
  await chooseSelect("首次消费起点", "最早保留位置（包含历史消息）");
  await chooseSelect("安全协议", "SASL_SSL（TLS + 用户名/密码）");
  await chooseSelect("SASL 认证机制", "SCRAM-SHA-512");
  fireEvent.change(screen.getByLabelText("SASL 用户名"), {
    target: { value: "kafka-user" },
  });
  const password = screen.getByLabelText("SASL 密码");
  expect(password).toHaveAttribute("type", "password");
  fireEvent.change(password, { target: { value: "fixture-sasl-password" } });
  fireEvent.click(screen.getByRole("button", { name: "保存触发器" }));
  await waitFor(() => expect(completed).toHaveBeenCalledWith("trigger-a"));
  expect(writes[0].body.connection).toEqual({
    bootstrap_servers: ["broker:9092"],
    security_protocol: "SASL_SSL",
    sasl_mechanism: "SCRAM-SHA-512",
    credential: {
      username: "kafka-user",
      password: "fixture-sasl-password",
      headers: {},
    },
  });
  expect(password).toHaveValue("");
  expect(reads.some((url) => url.includes("/connections?"))).toBe(false);
});

it("编辑已有 SASL 认证不回显密码，未选择更新时不发送凭据", async () => {
  directSource.security_protocol = "SASL_SSL";
  directSource.authentication_configured = true;
  const completed = editor(fixture);
  const password = await screen.findByLabelText("SASL 密码");
  expect(password).toHaveValue("");
  expect(password).toBeDisabled();
  fireEvent.change(screen.getByLabelText("路由名称"), {
    target: { value: "新的路由" },
  });
  fireEvent.click(screen.getByRole("button", { name: "保存触发器" }));
  await waitFor(() => expect(completed).toHaveBeenCalled());
  expect(writes[0].body.connection).not.toHaveProperty("credential");
});
