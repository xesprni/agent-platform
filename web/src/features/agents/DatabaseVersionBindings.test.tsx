/** 不同Doris主版本共用一个账号工具入口，版本仅由固定连接修订携带。 */
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { chooseSelect } from "../../test-support/select";
import { DatabaseBindings } from "./DatabaseBindings";
import { defaultConfig } from "./types";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("连接目录展示2/4，两连接添加后仍仅选择一次database.execute", async () => {
  const resources = [2, 4].map((version) => ({
    connection_id: `doris-${version}`,
    name: `数据源${version}`,
    kind: "doris",
    doris_version: version,
    revision: 1,
    enabled: true,
    deleted: false,
    default_database: "review",
    can_execute: true,
  }));
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      const selectedId = new URL(url, "https://console.test").searchParams.get(
        "connection_id",
      );
      const items = resources.filter(
        (item) => !selectedId || item.connection_id === selectedId,
      );
      return Response.json({ items, total: items.length });
    }),
  );
  let current = defaultConfig();
  current.tools.builtin = [];
  function Harness() {
    const [config, setConfig] = useState(current);
    current = config;
    return <DatabaseBindings config={config} onChange={setConfig} />;
  }
  render(<Harness />);
  for (const version of [2, 4]) {
    await chooseSelect(
      "选择数据库连接",
      `数据源${version} · Doris ${version} · r1`,
    );
    fireEvent.click(screen.getByRole("button", { name: "添加数据库连接" }));
    expect(
      await screen.findByRole("heading", { name: `数据源${version} · r1` }),
    ).toBeVisible();
    expect(
      await screen.findByText(
        `Doris ${version} · 默认数据库：review · 数据库账号权限`,
      ),
    ).toBeVisible();
  }
  expect(current.tools.builtin).toEqual(["database.execute"]);
  expect(
    current.tools.database_connections?.map((binding) => binding.connection_id),
  ).toEqual(["doris-2", "doris-4"]);
  expect(
    current.tools.database_connections?.every(
      (binding) => !("doris_version" in binding),
    ),
  ).toBe(true);
});
