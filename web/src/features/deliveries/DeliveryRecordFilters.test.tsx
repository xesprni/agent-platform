/** Topic 上下文和消息筛选都传到服务端，列表不请求逐条详情。 */
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { DeliveriesPage } from "./DeliveriesPage";
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "admin", tenant_id: "default" },
    can: () => true,
  }),
}));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it("标题展示Topic，五列表头，消息筛选保留目标和Workflow及时间范围", async () => {
  const reads: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input) => {
      const url = String(input);
      reads.push(url);
      if (url.includes("/delivery-destinations/target"))
        return Response.json({
          id: "target",
          name: "订单通知",
          description: "",
          kind: "kafka",
          enabled: true,
          revision: 1,
          active_version: 1,
          configuration: {
            kind: "kafka",
            topic: "demo.order.results",
            kafka: {
              bootstrap_servers: ["localhost:29092"],
              security_protocol: "PLAINTEXT",
              sasl_mechanism: "PLAIN",
            },
            timeout_seconds: 10,
            max_attempts: 5,
            retry_deadline_seconds: 86400,
            max_bytes: 1048576,
          },
          authentication_configured: false,
          created_at: "2026-12-05T01:00:00Z",
          updated_at: "2026-12-05T01:00:00Z",
          deleted_at: null,
        });
      if (url.includes("/policies/policy"))
        return Response.json({ id: "policy", name: "订单Workflow" });
      return Response.json({ total: 0, items: [] });
    }),
  );
  render(
    <RouterProvider
      router={createMemoryRouter(
        [{ path: "/deliveries", element: <DeliveriesPage /> }],
        {
          initialEntries: [
            "/deliveries?kind=kafka&destination_id=target&policy_id=policy&start_at=2026-12-04T16:00:00Z&end_at=2026-12-05T16:00:00Z",
          ],
        },
      )}
    />,
  );
  expect(
    await screen.findByRole("heading", {
      name: "Kafka Topic：demo.order.results",
    }),
  ).toBeInTheDocument();
  expect(screen.queryByLabelText("输出类型")).not.toBeInTheDocument();
  expect(
    screen.getAllByRole("columnheader").map((cell) => cell.textContent),
  ).toEqual(["Workflow", "消息内容", "发送时间", "发送状态", "操作"]);
  expect(screen.getByLabelText("Workflow")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("消息内容"), {
    target: { value: "ORD-DEMO-001" },
  });
  fireEvent.click(screen.getByRole("button", { name: "搜索" }));
  await waitFor(() =>
    expect(
      reads.some((url) => {
        const parsed = new URL(url, "http://local");
        return (
          parsed.pathname.endsWith("/deliveries") &&
          parsed.searchParams.get("message") === "ORD-DEMO-001" &&
          parsed.searchParams.get("destination_id") === "target" &&
          parsed.searchParams.get("policy_id") === "policy" &&
          parsed.searchParams.has("start_at") &&
          parsed.searchParams.has("end_at")
        );
      }),
    ).toBe(true),
  );
});
