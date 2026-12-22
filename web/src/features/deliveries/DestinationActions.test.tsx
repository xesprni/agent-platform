/** 二次确认必须先于写入；取消无副作用，未知结果只读核对。 */
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { DeliveryChannelsPage } from "./DeliveryChannelsPage";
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
function fixture(enabled: boolean, deleted = false) {
  return {
    id: "target",
    name: "确认演示目标",
    description: "说明",
    kind: "kafka",
    enabled,
    revision: 1,
    active_version: 1,
    configuration: {
      kind: "kafka",
      topic: "demo.results",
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
    deleted_at: deleted ? "2026-12-05T01:00:00Z" : null,
  };
}
function directory() {
  render(
    <RouterProvider
      router={createMemoryRouter(
        [
          {
            path: "/delivery-channels/:kind",
            element: <DeliveryChannelsPage />,
          },
        ],
        { initialEntries: ["/delivery-channels/kafka"] },
      )}
    />,
  );
}
it.each([
  { label: "启用", action: "enabled", enabled: false, deleted: false },
  { label: "停止", action: "enabled", enabled: true, deleted: false },
  { label: "删除", action: "delete", enabled: true, deleted: false },
  { label: "恢复", action: "restore", enabled: false, deleted: true },
])(
  "$label 先确认，取消无写入，确认后携带原修订提交一次",
  async ({ label, action, enabled, deleted }) => {
    const row = fixture(enabled, deleted),
      writes: { url: string; body: Record<string, unknown> }[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input, init) => {
        if (init?.method === "POST") {
          writes.push({ url: String(input), body: JSON.parse(init.body) });
          return Response.json({ ...row, revision: 2 });
        }
        return Response.json({ total: 1, items: [row] });
      }),
    );
    directory();
    await screen.findByText(row.name);
    fireEvent.click(screen.getByRole("button", { name: label }));
    let dialog = await screen.findByRole("alertdialog", {
      name: `确认${label}投递目标`,
    });
    expect(within(dialog).getByText(`目标：${row.name}`)).toBeInTheDocument();
    expect(writes).toHaveLength(0);
    fireEvent.click(within(dialog).getByRole("button", { name: "取消" }));
    await waitFor(() =>
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
    );
    expect(writes).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: label }));
    dialog = await screen.findByRole("alertdialog");
    fireEvent.click(
      within(dialog).getByRole("button", { name: `确认${label}` }),
    );
    await waitFor(() =>
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
    );
    expect(writes).toEqual([
      {
        url: `/admin/riskcenter/delivery-destinations/target/${action}`,
        body: {
          expected_revision: 1,
          ...(action === "enabled" ? { enabled: !enabled } : {}),
        },
      },
    ]);
  },
);
it("确认后网络结果未知，关闭确认且禁止再次写入，只读核对原操作", async () => {
  const row = fixture(false);
  let writes = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input, init) => {
      if (init?.method === "POST") {
        writes++;
        throw new TypeError("Failed to fetch");
      }
      return String(input).includes("/target")
        ? Response.json({ ...row, enabled: true, revision: 2 })
        : Response.json({ total: 1, items: [row] });
    }),
  );
  directory();
  await screen.findByText(row.name);
  fireEvent.click(screen.getByRole("button", { name: "启用" }));
  const dialog = await screen.findByRole("alertdialog");
  fireEvent.click(within(dialog).getByRole("button", { name: "确认启用" }));
  await waitFor(() =>
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
  );
  expect(screen.getByRole("button", { name: "启用" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "核对操作结果" }));
  await waitFor(() =>
    expect(
      screen.queryByRole("button", { name: "核对操作结果" }),
    ).not.toBeInTheDocument(),
  );
  expect(writes).toBe(1);
});
