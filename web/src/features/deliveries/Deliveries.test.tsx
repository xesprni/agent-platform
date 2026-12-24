/** 补投只改变投递状态，未知外部事实与敏感明细权限分别验证。 */
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { DeliveriesPage } from "./DeliveriesPage";
import { DeliveryDetail } from "./DeliveryDetail";
const auth = vi.hoisted(() => ({
  permissions: ["read", "data.read", "execute"],
}));
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "user", tenant_id: "tenant" },
    can: (permission: string) => auth.permissions.includes(permission),
  }),
}));
const item = {
  id: "delivery-1",
  run_id: "run-1",
  policy_id: "policy-1",
  policy_version: 2,
  output_id: "cache-review",
  kind: "redis",
  event_id: "risk-result:run-1",
  status: "UNKNOWN",
  attempt: 1,
  max_attempts: 5,
  error_code: "ACK_LOST",
  next_attempt_at: null,
  expires_at: "2026-11-03T00:00:00Z",
  created_at: "2026-10-27T00:00:00Z",
  sent_at: null,
};
let reads: string[];
let writes: string[];
let failRefresh: boolean;
let deliveryStatus: string;
let nextAttempt: string | null;
beforeEach(() => {
  reads = [];
  writes = [];
  failRefresh = false;
  deliveryStatus = item.status;
  nextAttempt = item.next_attempt_at;
  auth.permissions = ["read", "data.read", "execute"];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (init?.method === "POST") {
        writes.push(url);
        return Response.json(item);
      }
      reads.push(url);
      if (
        failRefresh &&
        writes.length &&
        url.endsWith("/deliveries/delivery-1")
      )
        return Response.json(
          { error: { code: "UNAVAILABLE", message: "刷新失败" } },
          { status: 503 },
        );
      if (url.includes("/policies"))
        return Response.json({ items: [], total: 0 });
      if (url.includes("/attempts"))
        return Response.json({ items: [], total: 0 });
      if (url.includes("/deliveries?"))
        return Response.json({
          items: [{ ...item, status: deliveryStatus }],
          total: 1,
        });
      return Response.json({
        ...item,
        status: deliveryStatus,
        next_attempt_at: nextAttempt,
        payload: { result: { score: 9 } },
        target: { id: "cache-review" },
        redis_command: { key: "customer:9" },
        payload_digest: "digest",
      });
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
function mount(path: string) {
  const router = createMemoryRouter(
    [
      { path: "/deliveries", element: <DeliveriesPage /> },
      { path: "/deliveries/:id", element: <DeliveryDetail /> },
    ],
    { initialEntries: [path] },
  );
  render(<RouterProvider router={router} />);
  return router;
}
async function retryAction() {
  await waitFor(() =>
    expect(
      screen.queryByRole("button", { name: /^(补投结果|重试投递)$/ }) ||
        screen.queryByRole("button", { name: "投递操作 cache-review" }),
    ).not.toBeNull(),
  );
  const direct = screen.queryByRole("button", {
    name: /^(补投结果|重试投递)$/,
  });
  if (direct) return direct;
  fireEvent.click(screen.getByRole("button", { name: "投递操作 cache-review" }));
  return screen.findByRole("menuitem", { name: /^(补投结果|重试投递)$/ });
}
it("没有data.read仍能查看摘要，但不会请求固定目标明细", async () => {
  auth.permissions = ["read"];
  mount("/deliveries");
  await screen.findByText("policy-1");
  expect(screen.getByText("结果未知")).toBeTruthy();
  expect(screen.queryByRole("link", { name: "查看详情" })).toBeNull();
  expect(reads.some((url) => url.endsWith("/delivery-1"))).toBe(false);
});
it("非法时间深链安全降级并提供可访问提示，不把非法值发送到服务端", async () => {
  mount("/deliveries?start_at=not-a-time&end_at=also-not-a-time");
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("URL 中的开始时间无效，已忽略");
  expect(alert).toHaveTextContent("URL 中的结束时间无效，已忽略");
  const listRequest = reads.find((url) => url.includes("/deliveries?"));
  expect(listRequest).toBeDefined();
  const query = new URL(listRequest ?? "/deliveries", "http://local")
    .searchParams;
  expect(query.has("start_at")).toBe(false);
  expect(query.has("end_at")).toBe(false);
});
it("补投后刷新失败只重读，不创建运行或重复POST", async () => {
  failRefresh = true;
  mount("/deliveries/delivery-1");
  fireEvent.click(await retryAction());
  fireEvent.click(screen.getByRole("button", { name: "确认补投" }));
  await screen.findByText(/操作已提交，但状态刷新失败/);
  expect(writes).toHaveLength(1);
  failRefresh = false;
  fireEvent.click(screen.getByRole("button", { name: "重新读取状态" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(writes).toEqual([
    expect.stringContaining("/deliveries/delivery-1/retry"),
  ]);
});
it("明细深链无数据权限时零网络请求", () => {
  auth.permissions = ["read", "execute"];
  mount("/deliveries/delivery-1");
  expect(
    screen.getByText("读取固定结果与目标需要读取和数据读取权限。"),
  ).toBeTruthy();
  expect(reads).toHaveLength(0);
});

it("已送达的投递不把残留排期呈现为下一次尝试", async () => {
  deliveryStatus = "SENT";
  nextAttempt = "2026-10-27T12:34:56Z";
  mount("/deliveries/delivery-1");
  await screen.findByText("已确认送达");
  expect(screen.getByText("不再自动重试")).toBeInTheDocument();
  expect(screen.queryByText(nextAttempt)).toBeNull();
});

it.each([
  ["PENDING", "/deliveries"],
  ["RETRY_WAIT", "/deliveries"],
  ["PENDING", "/deliveries/delivery-1"],
  ["RETRY_WAIT", "/deliveries/delivery-1"],
])("%s 状态在 %s 禁止重复补投", async (status, path) => {
  deliveryStatus = status;
  mount(path);
  const retry = await retryAction();
  expect(retry).toBeDisabled();
  fireEvent.click(retry);
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(writes).toHaveLength(0);
});

it("详情分区首次只读固定明细，选择尝试记录才请求并支持深链", async () => {
  const router = mount("/deliveries/delivery-1");
  await screen.findByText("投递事实");
  expect(reads.some((url) => url.includes("/attempts"))).toBe(false);
  await userEvent.click(screen.getByRole("tab", { name: "固定输出" }));
  expect(await screen.findByText("固定输出证据")).toBeInTheDocument();
  expect(reads.some((url) => url.includes("/attempts"))).toBe(false);
  await userEvent.click(screen.getByRole("tab", { name: "尝试记录" }));
  await waitFor(() =>
    expect(reads.some((url) => url.includes("/attempts"))).toBe(true),
  );
  expect(router.state.location.search).toContain("view=attempts");
});
