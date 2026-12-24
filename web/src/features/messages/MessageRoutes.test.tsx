/** 多策略消息验证分支读取、精确恢复、权限与持久回执防重。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup,
  fireEvent,
  screen,
  waitFor,
  within } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { MessageDetail } from "./MessageDetail";
import { MessagesPage } from "./MessagesPage";
import type { MessageRoute } from "./contracts";

const auth = vi.hoisted(() => ({
  permissions: ["read", "execute", "data.read"],
}));
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "operator", tenant_id: "tenant" },
    can: (permission: string) => auth.permissions.includes(permission),
  }),
}));
const message = {
  id: "message-a",
  source_id: "source-a",
  topic: "workflow-events",
  partition: 0,
  offset: 10,
  payload_digest: "digest",
  status: "RECEIVED",
  run_id: null,
  error_code: null,
  created_at: "2026-10-28T01:00:00Z",
  updated_at: "2026-10-28T01:00:01Z",
  policy_id: null,
  policy_name: null,
  scenario: null,
  payload_size: 100,
  metadata_size: 0,
  storage_status: "AVAILABLE",
  broker_timestamp: null,
  submit_attempts: 0,
  next_attempt_at: null,
  routing_mode: "TRIGGER",
  subscription_id: "subscription-a",
  route_count: 2,
  accepted_routes: 1,
  pending_routes: 1,
  rejected_routes: 0,
};
const routeA: MessageRoute = {
  id: "route-a",
  message_id: message.id,
  trigger_id: "trigger-a",
  trigger_name: "交易触发器",
  trigger_revision: 3,
  policy_id: "policy-a",
  policy_name: "策略 A",
  scenario: "payment",
  status: "SUBMIT_RETRY_WAIT",
  run_id: null,
  error_code: "VERSION_UNAVAILABLE",
  submit_attempts: 1,
  next_attempt_at: null,
  actor_id: "service-a",
  created_at: message.created_at,
  updated_at: message.updated_at,
  policy_version: null,
  run_status: null,
};
const routeB: MessageRoute = {
  ...routeA,
  id: "route-b",
  trigger_id: "trigger-b",
  trigger_name: "审核触发器",
  policy_id: "policy-b",
  policy_name: "策略 B",
  scenario: "review",
  status: "ACCEPTED",
  run_id: "run-b",
  error_code: null,
  policy_version: 2,
  run_status: "SUCCEEDED",
};
let reads: string[];
let writes: { url: string; body: Record<string, unknown> }[];
let failMessageRefresh: boolean;
let failAfterWrite: boolean;
let invalidRoute: boolean;
let wrongReceipt: boolean;
beforeEach(() => {
  reads = [];
  writes = [];
  failMessageRefresh = false;
  failAfterWrite = false;
  invalidRoute = false;
  wrongReceipt = false;
  auth.permissions = ["read", "execute", "data.read"];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (init?.method === "POST") {
        writes.push({ url, body: JSON.parse(String(init.body)) });
        if (failAfterWrite) failMessageRefresh = true;
        const isB = url.includes("/route-b/");
        return Response.json({
          id: "operation-a",
          message_id: message.id,
          route_id: wrongReceipt
            ? "unrelated-route"
            : isB
              ? routeB.id
              : routeA.id,
          action: url.endsWith("retry")
            ? "RETRY"
            : url.endsWith("replay")
              ? "REPLAY"
              : "REPROCESS",
          status: "ACCEPTED",
          run_id: "run-new",
          source_run_id: isB ? "run-b" : null,
          actor_id: "operator",
          version_mode: "ORIGINAL",
          error_code: null,
          created_at: message.created_at,
        });
      }
      reads.push(url);
      if (url.endsWith("/runs/run-b"))
        return Response.json({
          id: "run-b",
          business_id: "order-b",
          status: "SUCCEEDED",
        });
      if (url.includes("/statistics?"))
        return Response.json({
          total_messages: 1,
          stored_bytes: 100,
          pending_messages: 1,
          rejected_messages: 0,
          unavailable_payloads: 0,
          oldest_pending_at: message.created_at,
          total_routes: 2,
          pending_routes: 1,
          rejected_routes: 0,
        });
      if (url.includes("/routes?") && !url.includes("/attempts"))
        return Response.json({
          items: invalidRoute
            ? [{ ...routeA, message_id: "foreign-message" }]
            : [routeA, routeB],
          total: 2,
        });
      if (url.includes("/attempts?") || url.includes("/operations?"))
        return Response.json({ items: [], total: 0 });
      if (url.includes("/kafka/triggers")) {
        const trigger = {
          id: "trigger-a",
          name: "交易触发器",
          subscription_id: "subscription-a",
          connection_id: "connection-a",
          connection_name: "风险 Kafka",
          connection_revision: 1,
          topic: "workflow-events",
          policy_id: "policy-a",
          policy_name: "策略 A",
          scenario: "payment",
          enabled: true,
          revision: 3,
          service_identity_id: "service-a",
          initial_position: "LATEST",
          created_at: message.created_at,
        };
        return Response.json(
          url.includes("?") ? { items: [trigger], total: 1 } : trigger,
        );
      }
      if (url.includes("/policies"))
        return Response.json(
          url.includes("?")
            ? { items: [{ id: "policy-a", name: "策略 A" }], total: 1 }
            : { id: "policy-a", name: "策略 A" },
        );
      if (url.includes("/kafka/messages?"))
        return Response.json({ items: [message], total: 1 });
      if (url.endsWith(`/kafka/messages/${message.id}`)) {
        if (failMessageRefresh) throw new TypeError("fetch failed");
        return Response.json(message);
      }
      throw new Error(`未处理读取 ${url}`);
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
function mount(path = `/messages/${message.id}?view=routes`) {
  const router = createMemoryRouter(
    [
      { path: "/messages", element: <MessagesPage /> },
      { path: "/messages/:id", element: <MessageDetail /> },
    ],
    { initialEntries: [path] },
  );
  render(<RouterProvider router={router} />);
  return router;
}
async function openAction(policy: "A" | "B", action: string) {
  await screen.findByRole("table", { name: "消息策略处理" });
  fireEvent.click(
    screen.getByRole("button", { name: `策略 ${policy}恢复操作` }),
  );
  fireEvent.click(await screen.findByRole("menuitem", { name: action }));
}
it("同一消息展示两个独立策略，不请求旧整消息尝试或原文", async () => {
  mount();
  await screen.findByRole("table", { name: "消息策略处理" });
  expect(screen.getByRole("link", { name: "策略 A" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "策略 B" })).toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "消息恢复操作" }),
  ).not.toBeInTheDocument();
  expect(
    reads.some(
      (url) =>
        url.includes("/attempts") ||
        url.includes("/payload") ||
        url.includes("/operations"),
    ),
  ).toBe(false);
});
it("重试只提交失败策略分支，成功策略不被再次执行", async () => {
  mount();
  await openAction("A", "重试提交");
  expect(
    await screen.findByText(/策略：策略 A.*本次只处理此策略/),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "确认重试提交" }));
  await screen.findByText("操作已接受。");
  expect(writes).toHaveLength(1);
  expect(writes[0].url).toBe(
    "/admin/platform/kafka/messages/message-a/routes/route-a/retry",
  );
  expect(writes[0].body).toEqual({ idempotency_key: expect.any(String) });
});

it("策略主信息包含窄容器可读的提交和运行状态摘要", async () => {
  mount();
  await screen.findByRole("table", { name: "消息策略处理" });
  const [pendingSummary] = within(
    screen.getByRole("row", { name: /策略 A/ }),
  ).getAllByRole("cell");
  const [acceptedSummary] = within(
    screen.getByRole("row", { name: /策略 B/ }),
  ).getAllByRole("cell");
  expect(pendingSummary).toHaveTextContent(/提交：.*等待重新提交/);
  expect(pendingSummary).toHaveTextContent("VERSION_UNAVAILABLE");
  expect(acceptedSummary).toHaveTextContent(/提交：.*已接受/);
  expect(acceptedSummary).toHaveTextContent(/运行：.*成功/);
});
it("重新处理与快照回放使用选定分支的源运行和既有版本参数", async () => {
  mount();
  await openAction("B", "重新处理");
  await screen.findByText("order-b");
  fireEvent.click(screen.getByRole("button", { name: "确认重新处理" }));
  await screen.findByText("操作已接受。");
  expect(writes[0].url).toBe(
    "/admin/platform/kafka/messages/message-a/routes/route-b/reprocess",
  );
  expect(writes[0].body).toEqual({
    idempotency_key: expect.any(String),
    version_mode: "ORIGINAL",
  });
  expect(reads.filter((url) => url.includes("/runs/"))).toEqual([
    "/admin/platform/runs/run-b",
  ]);
});
it("打开指定策略记录才读取其尝试，切操作记录仍限定 route_id", async () => {
  mount();
  await screen.findByRole("table", { name: "消息策略处理" });
  const row = screen.getByRole("row", { name: /策略 A/ });
  fireEvent.click(within(row).getByRole("button", { name: "查看记录" }));
  await waitFor(() =>
    expect(reads.some((url) => url.includes("/routes/route-a/attempts?"))).toBe(
      true,
    ),
  );
  expect(reads.some((url) => url.includes("/route-b/attempts"))).toBe(false);
  fireEvent.click(screen.getByRole("tab", { name: "执行与操作" }));
  await waitFor(() =>
    expect(
      reads.some(
        (url) =>
          url.includes("/operations?") && url.includes("route_id=route-a"),
      ),
    ).toBe(true),
  );
});
it("分支提交成功后消息刷新失败，同次恢复只重新读取 GET", async () => {
  failAfterWrite = true;
  mount();
  await openAction("A", "重试提交");
  fireEvent.click(screen.getByRole("button", { name: "确认重试提交" }));
  await screen.findByText(/操作已提交，但状态刷新失败/);
  expect(writes).toHaveLength(1);
  failMessageRefresh = false;
  fireEvent.click(screen.getByRole("button", { name: "重新读取消息状态" }));
  await waitFor(() =>
    expect(
      screen.queryByText(/操作已提交，但状态刷新失败/),
    ).not.toBeInTheDocument(),
  );
  expect(writes).toHaveLength(1);
});
it("只有 read 权限可见分支摘要，但不展示恢复或读取尝试原文", async () => {
  auth.permissions = ["read"];
  mount();
  await screen.findByRole("table", { name: "消息策略处理" });
  expect(
    screen.queryByRole("button", { name: /恢复操作/ }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "查看记录" }),
  ).not.toBeInTheDocument();
  expect(reads.some((url) => /payload|attempts|operations/.test(url))).toBe(
    false,
  );
});
it("跨消息的分支响应被拒绝，不能显示或操作错误对象", async () => {
  invalidRoute = true;
  mount();
  await screen.findByText("策略处理记录与当前消息不一致。");
  expect(
    screen.queryByRole("table", { name: "消息策略处理" }),
  ).not.toBeInTheDocument();
  expect(writes).toHaveLength(0);
});
it("回执属于其他策略分支时不展示本次操作已接受", async () => {
  wrongReceipt = true;
  mount();
  await openAction("A", "重试提交");
  fireEvent.click(screen.getByRole("button", { name: "确认重试提交" }));
  await screen.findByText("操作回执与当前策略分支不一致。");
  expect(screen.queryByText("操作已接受。")).not.toBeInTheDocument();
});
it("目录将策略、触发器、状态与 Topic 一并交给服务端，并保持原文一行", async () => {
  mount(
    "/messages?policy_id=policy-a&trigger_id=trigger-a&status=REJECTED&topic=workflow-events",
  );
  await screen.findByRole("table", { name: "Kafka 消息目录" });
  const path = reads.find((url) => url.includes("/kafka/messages?"));
  expect(path).toContain("policy_id=policy-a");
  expect(path).toContain("trigger_id=trigger-a");
  expect(path).toContain("status=REJECTED");
  expect(path).toContain("topic=workflow-events");
  expect(
    screen
      .getByRole("table", { name: "Kafka 消息目录" })
      .querySelectorAll("tbody tr"),
  ).toHaveLength(1);
  expect(
    screen.getByRole("link", { name: "2 个策略处理" }),
  ).toBeInTheDocument();
  expect(screen.getByLabelText("来源编号")).toBeInTheDocument();
  expect(screen.getByLabelText("接收时间范围")).toBeInTheDocument();
});

it("消息主列保留窄容器所需的策略数量、处理汇总与接收时间", async () => {
  mount("/messages");
  const table = await screen.findByRole("table", { name: "Kafka 消息目录" });
  const [row] = within(table).getAllByRole("row").slice(1);
  const [summary] = within(row).getAllByRole("cell");
  expect(summary).toHaveTextContent("策略处理：2 项");
  expect(summary).toHaveTextContent("已接受 1 · 待提交 1 · 拒绝 0");
  expect(summary).toHaveTextContent("接收：");
  expect(
    within(summary).getByRole("link", { name: "workflow-events · 0:10" }),
  ).toHaveAttribute("href", expect.stringContaining("/messages/message-a"));
  expect(
    within(row).getByRole("link", { name: "按策略查看证据" }),
  ).toHaveAttribute("href", expect.stringContaining("view=routes"));
});
