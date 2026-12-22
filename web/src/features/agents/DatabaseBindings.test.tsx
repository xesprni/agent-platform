/** 新账号绑定、固定修订和旧 Doris 兼容通过真实表单交互验证。 */
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { chooseSelect, findSelectOption } from "../../test-support/select";
import { DatabaseBindings } from "./DatabaseBindings";
import { agentConfigSchema, defaultConfig } from "./types";

const resource = {
  connection_id: "mysql",
  name: "账户库",
  kind: "sql",
  revision: 4,
  enabled: true,
  deleted: false,
  default_database: null,
  can_execute: true,
};
function mount(initial = defaultConfig()) {
  let current = initial;
  function Harness() {
    const [config, setConfig] = useState(initial);
    current = config;
    return <DatabaseBindings config={config} onChange={setConfig} />;
  }
  render(<Harness />);
  return () => current;
}
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it("按账号模式添加固定连接和预算，移除保留其他用途权限与旧 Doris 绑定", async () => {
  const paths: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      paths.push(url);
      return Response.json({ items: [resource], total: 1 });
    }),
  );
  const initial = defaultConfig();
  initial.permissions.connection_ids = ["other"];
  initial.tools.builtin = ["doris.query"];
  initial.tools.doris_connections = [
    {
      connection_id: "legacy",
      revision: 2,
      catalog: "internal",
      database: "old_db",
      tables: ["old_table"],
      max_rows: 100,
      timeout_ms: 1000,
    },
  ];
  const read = mount(initial);
  expect(
    screen.getByText(/保存后可调试；正式会话使用已发布版本/),
  ).toBeVisible();
  await chooseSelect("选择数据库连接", "账户库 · MySQL · r4");
  fireEvent.click(screen.getByRole("button", { name: "添加数据库连接" }));
  await screen.findByRole("heading", { name: "账户库 · r4" });
  expect(read().tools.database_connections).toEqual([
    {
      binding_protocol_version: 1,
      access_mode: "database_account",
      connection_id: "mysql",
      revision: 4,
      max_rows: 1000,
      timeout_ms: 30000,
    },
  ]);
  expect(read().permissions.connection_ids).toEqual(["other", "mysql"]);
  expect(read().tools.builtin).toEqual(["doris.query", "database.execute"]);
  expect(read().tools.doris_connections).toEqual(
    initial.tools.doris_connections,
  );
  expect(screen.queryByLabelText("Doris 数据库")).not.toBeInTheDocument();
  expect(paths).toContain(
    "/admin/riskcenter/agent-resources/database?offset=0&limit=25&connection_id=mysql&revision=4",
  );
  fireEvent.change(screen.getByLabelText("数据库返回行数上限（行）"), {
    target: { value: "25" },
  });
  expect(read().tools.database_connections?.[0].max_rows).toBe(25);
  fireEvent.click(screen.getByRole("button", { name: "移除数据库绑定 mysql" }));
  expect(read().tools.database_connections).toEqual([]);
  expect(read().permissions.connection_ids).toEqual(["other", "mysql"]);
  expect(read().tools.builtin).toEqual(["doris.query", "database.execute"]);
  expect(read().tools.doris_connections).toEqual(
    initial.tools.doris_connections,
  );
});
it("修订分页只显式换版，错误对象的目录响应不能冒充当前固定连接", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      if (url.includes("/revisions"))
        return Response.json({
          items: [{ revision: url.includes("offset=25") ? 1 : 4 }],
          total: 26,
        });
      if (url.includes("revision=1"))
        return Response.json({
          items: [{ ...resource, connection_id: "wrong", revision: 1 }],
          total: 1,
        });
      return Response.json({ items: [resource], total: 1 });
    }),
  );
  const initial = defaultConfig();
  initial.tools.database_connections = [
    {
      binding_protocol_version: 1,
      access_mode: "database_account",
      connection_id: "mysql",
      revision: 4,
      max_rows: 100,
      timeout_ms: 1000,
    },
  ];
  const read = mount(initial);
  await screen.findByRole("heading", { name: "账户库 · r4" });
  fireEvent.click(screen.getByRole("button", { name: "更换数据库修订" }));
  expect(
    screen.getByText(
      /更换修订只修改当前草稿；既有运行继续使用接受时固定的连接修订/,
    ),
  ).toBeVisible();
  await findSelectOption("数据库固定连接修订", "r4");
  fireEvent.keyDown(screen.getByRole("listbox"), { key: "Escape" });
  const next = screen.getAllByRole("button", { name: "下一页" });
  fireEvent.click(next[next.length - 1]);
  await chooseSelect("数据库固定连接修订", "r1");
  await screen.findByText(/服务端响应与接口契约不一致/);
  expect(read().tools.database_connections?.[0].revision).toBe(1);
  expect(
    screen.queryByRole("heading", { name: "账户库 · r1" }),
  ).not.toBeInTheDocument();
});
it("账号绑定接受大行数且可重读，非法数值和旧Agent格式被拒绝", () => {
  const initial = defaultConfig();
  initial.tools.database_connections = [
    {
      binding_protocol_version: 1,
      access_mode: "database_account",
      connection_id: "mysql",
      revision: 4,
      max_rows: 1000,
      timeout_ms: 30000,
    },
  ];
  expect(agentConfigSchema.safeParse(initial).success).toBe(true);
  const excessive = {
    ...initial,
    tools: {
      ...initial.tools,
      database_connections: initial.tools.database_connections.map(
        (binding) => ({ ...binding, max_rows: 1001 }),
      ),
    },
  };
  expect(
    agentConfigSchema.parse(excessive).tools.database_connections?.[0].max_rows,
  ).toBe(1001);
  for (const maxRows of [20000, Number.MAX_SAFE_INTEGER]) {
    excessive.tools.database_connections[0].max_rows = maxRows;
    expect(
      agentConfigSchema.parse(excessive).tools.database_connections?.[0]
        .max_rows,
    ).toBe(maxRows);
  }
  for (const maxRows of [
    0,
    -1,
    1.5,
    Number.MAX_SAFE_INTEGER + 1,
    Infinity,
    NaN,
  ]) {
    excessive.tools.database_connections[0].max_rows = maxRows;
    expect(agentConfigSchema.safeParse(excessive).success).toBe(false);
  }
  expect(
    agentConfigSchema.safeParse({ ...initial, schema_version: 3 }).success,
  ).toBe(false);
  const parsed = agentConfigSchema.parse(initial);
  expect(parsed.tools.database_connections).toEqual(
    initial.tools.database_connections,
  );
});

it("选择层拒绝非整数且保留未应用数值，修正为大行数后合并到Profile草稿", async () => {
  const { AgentToolFields } = await import("./AgentToolFields");
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      url.includes("/agent-tools")
        ? Response.json({ items: [] })
        : Response.json({ items: [resource], total: 1 }),
    ),
  );
  const initial = defaultConfig();
  initial.permissions.connection_ids = ["mysql"];
  initial.tools.database_connections = [
    {
      binding_protocol_version: 1,
      access_mode: "database_account",
      connection_id: "mysql",
      revision: 4,
      max_rows: 100,
      timeout_ms: 1000,
    },
  ];
  let current = initial;
  function Harness() {
    const [config, setConfig] = useState(initial);
    current = config;
    return <AgentToolFields config={config} onChange={setConfig} layered />;
  }
  render(<Harness />);
  fireEvent.click(screen.getByRole("button", { name: "调整数据库账号执行" }));
  const rows = await screen.findByLabelText("数据库返回行数上限（行）");
  fireEvent.change(rows, { target: { value: "1.5" } });
  fireEvent.click(screen.getByRole("button", { name: "应用选择" }));
  await screen.findByText(/请核对数据库绑定/);
  expect(rows).toHaveValue(1.5);
  expect(current.tools.database_connections?.[0].max_rows).toBe(100);
  fireEvent.change(rows, { target: { value: "20000" } });
  fireEvent.click(screen.getByRole("button", { name: "应用选择" }));
  expect(current.tools.database_connections?.[0].max_rows).toBe(20000);
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});
