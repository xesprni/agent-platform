/** 连接资源发现与账号执行分开显示，修改其中一项不会静默改变另一项。 */
import { useState } from "react";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AgentResourcePermissions } from "./AgentResourcePermissions";
import { DatabaseBindings } from "./DatabaseBindings";
import { defaultConfig, type AgentConfig } from "./types";

const binding = {
  binding_protocol_version: 1 as const,
  access_mode: "database_account" as const,
  connection_id: "mysql",
  revision: 1,
  max_rows: 100,
  timeout_ms: 1000,
};

beforeEach(() => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      if (url.includes("/agent-resources/database")) {
        return Response.json({
          items: [
            {
              connection_id: "mysql",
              name: "账户库",
              kind: "sql",
              revision: 1,
              enabled: true,
              deleted: false,
              can_execute: true,
              default_database: "app",
            },
          ],
          total: 1,
        });
      }
      const items = url.includes("/connections?")
        ? [
            { id: "mysql", name: "账户库" },
            { id: "dev", name: "开发库" },
          ]
        : [];
      return Response.json({ items, total: items.length });
    }),
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function mount(initial: AgentConfig, showBindings = false) {
  let current = initial;
  function Harness() {
    const [config, setConfig] = useState(initial);
    current = config;
    return (
      <>
        <AgentResourcePermissions config={config} onChange={setConfig} />
        {showBindings && (
          <DatabaseBindings config={config} onChange={setConfig} />
        )}
      </>
    );
  }
  render(<Harness />);
  return () => current;
}

it("区分资源可见与执行绑定，包括页外授权；勾选资源不增加工具或绑定", async () => {
  const initial = defaultConfig();
  initial.permissions.connection_ids = ["mysql", "outside"];
  initial.tools.database_connections = [
    binding,
    { ...binding, connection_id: "outside" },
  ];
  const read = mount(initial);
  const region = within(screen.getByRole("region", { name: "连接权限" }));
  const mysql = await region.findByLabelText("账户库");
  const dev = region.getByLabelText("开发库");
  expect(mysql).toHaveAccessibleDescription("mysql · 已绑定数据库执行");
  expect(dev).toHaveAccessibleDescription("dev · 未绑定数据库执行");
  expect(
    region.getByLabelText("outside（已授权，未在本页或当前不可见）"),
  ).toHaveAccessibleDescription("已绑定数据库执行");
  expect(region.getByText(/勾选只授予连接发现与资源访问权限/)).toBeVisible();
  fireEvent.click(dev);
  expect(dev).toHaveAccessibleDescription("dev · 仅资源可见");
  expect(read().permissions.connection_ids).toEqual([
    "mysql",
    "outside",
    "dev",
  ]);
  expect(read().tools).toEqual(initial.tools);
  fireEvent.click(mysql);
  expect(mysql).not.toBeChecked();
  expect(mysql).toHaveAccessibleDescription("mysql · 已绑定数据库执行");
  expect(read().tools).toEqual(initial.tools);
});

it("移除执行绑定后资源仍被授权，状态更新为仅资源可见", async () => {
  const initial = defaultConfig();
  initial.permissions.connection_ids = ["mysql"];
  initial.tools.database_connections = [binding];
  const read = mount(initial, true);
  const region = within(screen.getByRole("region", { name: "连接权限" }));
  const mysql = await region.findByLabelText("账户库");
  expect(mysql).toHaveAccessibleDescription("mysql · 已绑定数据库执行");
  fireEvent.click(screen.getByRole("button", { name: "移除数据库绑定 mysql" }));
  expect(mysql).toBeChecked();
  expect(mysql).toHaveAccessibleDescription("mysql · 仅资源可见");
  expect(read().permissions.connection_ids).toEqual(["mysql"]);
  expect(read().tools.database_connections).toEqual([]);
});
