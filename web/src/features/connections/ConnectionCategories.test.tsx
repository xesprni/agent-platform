/** 独立HTTP/数据库目录与创建入口保留原资源编号、凭据边界和深链。 */
import { beforeEach, afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { ConnectionsPage } from "./ConnectionsPage";
import {
  ConnectionCreatePage,
  ConnectionDetailPage,
  ConnectionEditPage,
} from "./ConnectionPages";
import { ToastProvider } from "../../components/Toast";
import { findSelectOption } from "../../test-support/select";
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "u",
      tenant_id: "t",
      permissions: ["read", "connections.manage"],
    },
    can: () => true,
  }),
}));
const http = {
  id: "http-one",
  name: "订单API",
  kind: "http",
  revision: 1,
  active_revision: 1,
  secret_ref: "http-one",
  credential_generation: 1,
  enabled: true,
  config: { base_url: "https://api.example.invalid" },
};
const database = {
  ...http,
  id: "db-one",
  secret_ref: "db-one",
  name: "Doris数据仓库",
  kind: "doris",
  config: { host: "db.example.invalid", port: 9030, doris_version: 4 },
};
let calls: { path: string; method: string; body?: Record<string, unknown> }[];
beforeEach(() => {
  calls = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      const path = String(input).replace("/admin/riskcenter", "");
      const method = options?.method ?? "GET";
      calls.push({
        path,
        method,
        body: options?.body ? JSON.parse(String(options.body)) : undefined,
      });
      if (path.startsWith("/connections?"))
        return Response.json({
          items: [
            new URL(path, "http://test").searchParams.get("category") === "http"
              ? http
              : database,
          ],
          total: 1,
        });
      if (path === "/connections" && method === "POST")
        return Response.json(http);
      if (path === "/connections/http-one") return Response.json(http);
      if (path === "/connections/db-one") return Response.json(database);
      throw new Error(`未声明请求 ${path}`);
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
function mount(path: string) {
  const router = createMemoryRouter(
    [
      { path: "/connections", element: <ConnectionsPage /> },
      { path: "/http-apis", element: <ConnectionsPage category="http" /> },
      ...["/connections", "/http-apis"].flatMap((base) => [
        { path: `${base}/new`, element: <ConnectionCreatePage /> },
        { path: `${base}/:id`, element: <ConnectionDetailPage /> },
        { path: `${base}/:id/edit`, element: <ConnectionEditPage /> },
      ]),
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
it("两个目录向服务端传分组条件，HTTP详情链接归属独立目录", async () => {
  mount("/http-apis");
  expect(
    await screen.findByRole("heading", { name: "Http API 管理" }),
  ).toBeInTheDocument();
  expect(await screen.findByRole("link", { name: "订单API" })).toHaveAttribute(
    "href",
    "/http-apis/http-one?returnTo=%2Fhttp-apis",
  );
  expect(calls.some((call) => call.path.includes("category=http"))).toBe(true);
  expect(screen.queryByText("Doris数据仓库")).not.toBeInTheDocument();
});
it("HTTP创建类型固定，只显示HTTP字段，保存后进入HTTP详情", async () => {
  const router = mount("/http-apis/new");
  expect(
    screen.getByRole("heading", { name: "新建 HTTP API" }),
  ).toBeInTheDocument();
  expect(screen.getByRole("combobox", { name: "类型" })).toBeDisabled();
  expect(screen.queryByLabelText("主机")).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("名称"), {
    target: { value: "订单API" },
  });
  fireEvent.change(screen.getByLabelText("Base URL"), {
    target: { value: "https://api.example.invalid" },
  });
  fireEvent.click(screen.getByRole("button", { name: "登记连接" }));
  await waitFor(() =>
    expect(router.state.location.pathname).toBe("/http-apis/http-one"),
  );
  const request = calls.find((call) => call.method === "POST");
  expect(request?.body?.kind).toBe("http");
  expect(request?.body?.config).toHaveProperty(
    "base_url",
    "https://api.example.invalid",
  );
  expect(request?.body?.config).not.toHaveProperty("doris_version");
  expect(request?.body?.config).not.toHaveProperty("host");
});
it("数据库新建入口不能选择HTTP类型，取消保留原目录", async () => {
  const router = mount("/connections/new");
  expect(
    screen.getByRole("heading", { name: "新建数据库连接" }),
  ).toBeInTheDocument();
  await findSelectOption("类型", "Doris 4");
  expect(
    screen.queryByRole("option", { name: "Kafka" }),
  ).not.toBeInTheDocument();
  expect(
    screen.getByRole("option", { name: "PostgreSQL" }),
  ).toBeInTheDocument();
  expect(
    screen.queryByRole("option", { name: "HTTP API" }),
  ).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("combobox", { name: "类型" }));
  fireEvent.click(screen.getByRole("link", { name: "取消" }));
  await waitFor(() =>
    expect(router.state.location.pathname).toBe("/connections"),
  );
  expect(calls.every((call) => call.method === "GET")).toBe(true);
});
it("已有HTTP旧深链自动定位独立目录并保留返回来源", async () => {
  const router = mount(
    "/connections/http-one?returnTo=%2Fhttp-apis%3Fpage%3D2",
  );
  await screen.findByRole("heading", { name: "订单API" });
  expect(router.state.location.pathname).toBe("/http-apis/http-one");
  expect(
    new URLSearchParams(router.state.location.search).get("returnTo"),
  ).toBe("/http-apis?page=2");
  expect(screen.getByRole("link", { name: "编辑配置" })).toHaveAttribute(
    "href",
    expect.stringContaining("/http-apis/http-one/edit"),
  );
});

it.each([
  ["clickhouse", "ClickHouse", "8443"],
  ["starrocks", "StarRocks", "9030"],
])("数据库新建支持%s并隔离Doris配置", async (kind, label, port) => {
  mount("/connections/new");
  fireEvent.click(screen.getByRole("combobox", { name: "类型" }));
  fireEvent.click(await findSelectOption("类型", label));
  expect(screen.getByLabelText("端口")).toHaveValue(Number(port));
  expect(screen.queryByLabelText("Doris 版本")).not.toBeInTheDocument();
  expect(screen.queryByLabelText("Base URL")).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("名称"), { target: { value: label } });
  fireEvent.change(screen.getByLabelText("主机"), {
    target: { value: "db.example.invalid" },
  });
  fireEvent.click(screen.getByRole("button", { name: "登记连接" }));
  await waitFor(() =>
    expect(
      calls.some((c) => c.method === "POST" && c.body?.kind === kind),
    ).toBe(true),
  );
  const config = calls.find((c) => c.method === "POST")?.body?.config as Record<
    string,
    unknown
  >;
  expect(config.port).toBe(Number(port));
  expect(config).not.toHaveProperty("doris_version");
  expect(config).not.toHaveProperty("kafka_bootstrap_servers");
});
