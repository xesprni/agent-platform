/** 表单直接配置协议，响应丢失只读核验，不重发。 */
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { DestinationEditorPage } from "./DestinationEditorPage";
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "operator" }, can: () => true }),
}));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it.each(["kafka", "http", "websocket"])(
  "%s 新建在目标页面直接配置连接，没有 Workflow 选择器",
  async (kind) => {
    render(
      <RouterProvider
        router={createMemoryRouter(
          [
            {
              path: "/delivery-channels/:kind/new",
              element: <DestinationEditorPage />,
            },
          ],
          { initialEntries: [`/delivery-channels/${kind}/new`] },
        )}
      />,
    );
    expect(screen.getByLabelText("目标名称")).toBeInTheDocument();
    expect(
      screen.queryByRole("switch", { name: "启用投递目标" }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByLabelText(
        kind === "kafka"
          ? "Kafka Broker 地址"
          : kind === "http"
            ? "HTTP API 连接地址"
            : "WebSocket 连接地址",
      ),
    ).toBeInTheDocument();
    expect(
      screen.queryByText("选择 Workflow 配置投递"),
    ).not.toBeInTheDocument();
  },
);
it("保存响应丢失后锁住表单，通过 operation_id 核验原请求，不重复 POST", async () => {
  let body: Record<string, unknown> = {};
  const writes: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input, init) => {
      const url = String(input);
      if (init?.method === "POST") {
        writes.push(url);
        body = JSON.parse(init.body);
        throw new TypeError("Failed to fetch");
      }
      return Response.json({
        id: body.operation_id,
        name: body.name,
        description: "",
        kind: "http",
        enabled: body.enabled,
        revision: 1,
        active_version: 1,
        configuration: {
          kind: "http",
          url: "https://example.com/results",
          operation_id: body.operation_id,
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
    }),
  );
  render(
    <RouterProvider
      router={createMemoryRouter(
        [
          {
            path: "/delivery-channels/:kind/new",
            element: <DestinationEditorPage />,
          },
          { path: "/delivery-channels/http", element: <p>已返回目标列表</p> },
        ],
        { initialEntries: ["/delivery-channels/http/new"] },
      )}
    />,
  );
  fireEvent.change(screen.getByLabelText("目标名称"), {
    target: { value: "回调目标" },
  });
  fireEvent.change(screen.getByLabelText("HTTP API 连接地址"), {
    target: { value: "https://example.com/results" },
  });
  fireEvent.click(screen.getByRole("button", { name: "保存投递目标" }));
  expect(
    await screen.findByRole("button", { name: "核对保存结果" }),
  ).toBeInTheDocument();
  expect(screen.getByLabelText("目标名称")).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "核对保存结果" }));
  await waitFor(() =>
    expect(screen.getByText("已返回目标列表")).toBeInTheDocument(),
  );
  expect(writes).toHaveLength(1);
  expect(body).not.toHaveProperty("policy_id");
  expect(body.enabled).toBe(false);
});

/** 配置保存必须保留实时读取的启停状态，避免移除开关后悄然重新启用。 */
it.each([true, false])(
  "编辑保存保持原启用状态 %s，表单不提供启停开关",
  async (enabled) => {
    const row = {
      id: "target",
      name: "现有投递目标",
      description: "说明",
      kind: "http",
      enabled,
      revision: 3,
      active_version: 2,
      configuration: {
        kind: "http",
        url: "https://example.com/results",
        timeout_seconds: 10,
        max_attempts: 5,
        retry_deadline_seconds: 86400,
        max_bytes: 1048576,
      },
      authentication_configured: false,
      created_at: "2026-12-05T01:00:00Z",
      updated_at: "2026-12-05T01:00:00Z",
      deleted_at: null,
    };
    let submitted: Record<string, unknown> | undefined;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_input, init) => {
        if (init?.method === "PATCH") {
          submitted = JSON.parse(init.body);
          return Response.json({ ...row, revision: 4, active_version: 3 });
        }
        return Response.json(row);
      }),
    );
    render(
      <RouterProvider
        router={createMemoryRouter(
          [
            {
              path: "/delivery-channels/:kind/:id/edit",
              element: <DestinationEditorPage />,
            },
            { path: "/delivery-channels/http", element: <p>已返回目标列表</p> },
          ],
          { initialEntries: ["/delivery-channels/http/target/edit"] },
        )}
      />,
    );
    await screen.findByLabelText("目标名称");
    expect(
      screen.queryByRole("switch", { name: "启用投递目标" }),
    ).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("目标说明"), {
      target: { value: "修改说明" },
    });
    fireEvent.click(screen.getByRole("button", { name: "保存投递目标" }));
    await screen.findByText("已返回目标列表");
    expect(submitted).toMatchObject({
      enabled,
      expected_revision: 3,
      description: "修改说明",
    });
  },
);
