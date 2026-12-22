/** 外部投递分组、类型隔离和配置入口，均使用真实路由参数及接口查询。 */
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { DeliveryChannelsPage } from "./DeliveryChannelsPage";
import { navigation } from "../../app/navigation";
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "operator", tenant_id: "tenant" },
    can: () => true,
  }),
}));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it("结果投递从工作空间移入独立分组，三种方式及记录入口齐全", () => {
  expect(
    navigation
      .find((group) => group.title === "工作空间")
      ?.items.some((item) => item.path === "/deliveries"),
  ).toBe(false);
  expect(
    navigation
      .find((group) => group.title === "结果投递与通知")
      ?.items.map((item) => item.title),
  ).toEqual(["Kafka Producer", "Http API Callback", "WebSocket Push", "投递记录"]);
});
it.each(["kafka", "http", "websocket"])(
  "%s 目录直接管理独立目标，编辑不跳回 Workflow",
  async (kind) => {
    const reads: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input) => {
        const url = String(input);
        reads.push(url);
        if (url.includes("/history?"))
          return Response.json({
            total: 1,
            items: [
              {
                id: "audit",
                actor: "admin",
                action: "delivery.destination.create",
                created_at: "2026-12-04T16:23:58Z",
                payload: { version: 1 },
              },
            ],
          });
        if (url.includes("/delivery-destinations?"))
          return Response.json({
            total: 1,
            items: [
              {
                id: "destination",
                name: "独立结果目标",
                description: "目标说明",
                kind,
                enabled: true,
                revision: 1,
                active_version: 1,
                configuration: {
                  kind,
                  url: "https://example.com/results",
                  topic: "external-result",
                  kafka: {
                    bootstrap_servers: ["kafka:9092"],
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
              },
            ],
          });
        return Response.json({ total: 0, items: [] });
      }),
    );
    render(
      <RouterProvider
        router={createMemoryRouter(
          [
            {
              path: "/delivery-channels/:kind",
              element: <DeliveryChannelsPage />,
            },
          ],
          { initialEntries: [`/delivery-channels/${kind}`] },
        )}
      />,
    );
    expect(await screen.findByText("独立结果目标")).toBeInTheDocument();
    if (kind === "kafka")
      expect(
        screen.getByRole("heading", { name: "Kafka Producer Management" }),
      ).toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "查看投递记录" }),
    ).not.toBeInTheDocument();
    expect(
      reads.some((url) => url.includes(`/delivery-destinations?kind=${kind}`)),
    ).toBe(true);
    expect(screen.getByRole("link", { name: "编辑" })).toHaveAttribute(
      "href",
      `/delivery-channels/${kind}/destination/edit`,
    );
    expect(screen.getByRole("link", { name: "投递记录" })).toHaveAttribute(
      "href",
      `/deliveries?kind=${kind}&destination_id=destination`,
    );
    fireEvent.click(screen.getByRole("button", { name: "操作日志" }));
    expect(
      await screen.findByRole("dialog", { name: "操作日志" }),
    ).toBeInTheDocument();
    expect(await screen.findByText("admin")).toBeInTheDocument();
    expect(screen.getByText("配置版本 v1")).toBeInTheDocument();
    expect(screen.getByText("2026/12/05 00:23:58")).toBeInTheDocument();
    expect(document.querySelector(".drawer-overlay--right")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "关闭侧栏" }));
    await waitFor(() =>
      expect(
        screen.queryByRole("dialog", { name: "操作日志" }),
      ).not.toBeInTheDocument(),
    );
  },
);
