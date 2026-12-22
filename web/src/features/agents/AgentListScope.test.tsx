/** 名单范围控件明确区分空选与当前租户授权，不从目录推导权限。 */
import { useState } from "react";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { AgentResourcePermissions } from "./AgentResourcePermissions";
import { defaultConfig, type AgentConfig } from "./types";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
function mount(disabled = false) {
  let current = defaultConfig();
  const changed = vi.fn();
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({
        items: [{ id: "list-1", name: "合成名单", enabled: true }],
        total: 1,
      }),
    ),
  );
  function Harness() {
    const [config, setConfig] = useState<AgentConfig>(current);
    return (
      <AgentResourcePermissions
        config={config}
        disabled={disabled}
        onChange={(next) => {
          current = next;
          changed(next);
          setConfig(next);
        }}
      />
    );
  }
  render(<Harness />);
  return { read: () => current, changed };
}

it("资源权限不再展示或请求名单功能", async () => {
  const { read } = mount();
  await screen.findByRole("region", { name: "策略权限" });
  expect(screen.queryByLabelText("名单访问范围")).not.toBeInTheDocument();
  expect(
    screen.queryByRole("region", { name: "名单权限" }),
  ).not.toBeInTheDocument();
  expect(read().permissions.list_scope).toEqual({
    mode: "selected",
    list_ids: [],
  });
  const fetcher = vi.mocked(fetch);
  expect(
    fetcher.mock.calls.every(([url]) => !String(url).includes("/lists")),
  ).toBe(true);
});
