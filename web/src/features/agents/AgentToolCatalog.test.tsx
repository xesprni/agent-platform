/** 工具筛选只改变展示，不自动选择新增能力或改变已有中断。 */
import { useState } from "react";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { chooseSelect } from "../../test-support/select";
import { AgentToolFields } from "./AgentToolFields";
import { defaultConfig, type AgentConfig } from "./types";
import { agentToolLimits } from "../../api/generated/agentToolLimits";
import { agentCreationTools } from "../../api/generated/agentCreationTools";
import type { ToolFamily } from "./toolContracts";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("能发现三类新增工具，按类别/说明筛选且保留原已选项", async () => {
  const entries: { name: string; family: ToolFamily; description: string }[] = [
    { name: "rules.list", family: "rules", description: "策略目录" },
    {
      name: "data_operations.validate",
      family: "data_operations",
      description: "静态检查取数定义",
    },
    {
      name: "connections.get",
      family: "connections",
      description: "读取固定连接修订",
    },
    {
      name: "database.receipts.get",
      family: "database_receipts",
      description: "核验未知数据库结果",
    },
  ];
  const items = entries.map((entry) => ({
    ...entry,
    wire_name: entry.name.replaceAll(".", "_"),
    input_schema: {},
    required_permissions: ["read"],
    available: true,
    forced_interrupt: false,
    analysis_allowed: true,
    side_effect: false,
  }));
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      Response.json(
        url.includes("agent-tools") ? { items } : { items: [], total: 0 },
      ),
    ),
  );
  let current = defaultConfig();
  current.tools.builtin = ["rules.list"];
  current.execution.interrupt_tools = ["rules.list"];
  function Harness() {
    const [config, setConfig] = useState(current);
    return (
      <AgentToolFields
        config={config}
        onChange={(next) => {
          current = next;
          setConfig(next);
        }}
      />
    );
  }
  render(<Harness />);
  expect(
    await screen.findByRole("checkbox", { name: "rules.list" }),
  ).toBeChecked();
  await chooseSelect(screen.getByLabelText("工具类别"), "数据操作");
  expect(
    screen.queryByRole("checkbox", { name: "rules.list" }),
  ).not.toBeInTheDocument();
  await userEvent.click(
    screen.getByRole("checkbox", { name: "data_operations.validate" }),
  );
  expect(current.tools.builtin).toEqual([
    "rules.list",
    "data_operations.validate",
  ]);
  expect(current.execution.interrupt_tools).toEqual(["rules.list"]);
  await chooseSelect(screen.getByLabelText("工具类别"), "全部类别");
  fireEvent.change(screen.getByLabelText("搜索内置工具"), {
    target: { value: "未知数据库" },
  });
  expect(
    screen.getByRole("checkbox", { name: "database.receipts.get" }),
  ).not.toBeChecked();
  expect(
    screen.queryByRole("checkbox", { name: "connections.get" }),
  ).not.toBeInTheDocument();
  expect(current.tools.builtin).toEqual([
    "rules.list",
    "data_operations.validate",
  ]);
  fireEvent.change(screen.getByLabelText("搜索内置工具"), {
    target: { value: "不存在的工具" },
  });
  expect(screen.getByText("没有匹配的内置工具。")).toBeVisible();
});

function catalogItem(name: string, available = true) {
  return {
    name,
    wire_name: name.replaceAll(".", "_"),
    description: name,
    input_schema: {},
    required_permissions: ["read"],
    available,
    forced_interrupt: false,
    analysis_allowed: true,
    side_effect: false,
    family: "rules",
  };
}
function selectionHarness(
  initial: AgentConfig,
  onChange: (config: AgentConfig) => void,
) {
  return function Harness() {
    const [config, setConfig] = useState(initial);
    return (
      <AgentToolFields
        config={config}
        onChange={(next) => {
          setConfig(next);
          onChange(next);
        }}
      />
    );
  };
}
it("全选新建工具即时提示缺失范围；不自动授予租户权限，显式授权后提示消失", async () => {
  expect(agentCreationTools.policy).toBe("rules.create_policy");
  expect(agentCreationTools).not.toHaveProperty("list");
  expect(agentCreationTools.skill).toBe("skills.create");
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      Response.json(
        url.includes("agent-tools")
          ? {
              items: [
                catalogItem(agentCreationTools.policy),
                { ...catalogItem(agentCreationTools.skill), family: "skills" },
              ],
            }
          : { items: [], total: 0 },
      ),
    ),
  );
  let current = defaultConfig();
  const permissions = structuredClone(current.permissions);
  const Harness = selectionHarness(current, (next) => {
    current = next;
  });
  const mounted = render(<Harness />);
  const all = await screen.findByRole("button", { name: "全选可用工具" });
  await userEvent.click(all);
  expect(screen.getAllByRole("alert")).toHaveLength(2);
  expect(
    screen.getByText(/已选择新建策略工具 rules.create_policy/),
  ).toBeVisible();
  expect(screen.queryByText(/已选择新建名单工具/)).not.toBeInTheDocument();
  expect(screen.getByText(/已选择新建 Skill 工具 skills.create/)).toBeVisible();
  expect(current.permissions).toEqual(permissions);
  mounted.rerender(
    <AgentToolFields
      config={{
        ...current,
        permissions: {
          ...current.permissions,
          policy_scope: "tenant",
          skill_scope: { mode: "tenant", skill_ids: [] },
        },
      }}
      onChange={vi.fn()}
    />,
  );
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});
it("全选覆盖完整可用目录并去重保留未知项，清空目录选择确认后仅移除对应中断", async () => {
  const items = [
    catalogItem("rules.list"),
    catalogItem("database.receipts.get"),
    catalogItem("connections.get", false),
  ];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      Response.json(
        url.includes("agent-tools") ? { items } : { items: [], total: 0 },
      ),
    ),
  );
  let current = defaultConfig();
  current.tools.builtin = ["legacy.hidden", "rules.list", "rules.list"];
  current.execution.interrupt_tools = ["rules.list", "legacy.hidden"];
  const Harness = selectionHarness(current, (next) => {
    current = next;
  });
  render(<Harness />);
  const user = userEvent.setup();
  await screen.findByRole("checkbox", { name: "rules.list" });
  fireEvent.change(screen.getByLabelText("搜索内置工具"), {
    target: { value: "database.receipts" },
  });
  await user.click(screen.getByRole("button", { name: "全选可用工具" }));
  expect(current.tools.builtin).toEqual([
    "legacy.hidden",
    "rules.list",
    "database.receipts.get",
  ]);
  expect(current.execution.interrupt_tools).toEqual([
    "rules.list",
    "legacy.hidden",
  ]);
  expect(screen.getByRole("button", { name: "全选可用工具" })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "清空目录内选择" }));
  const dialog = await screen.findByRole("alertdialog", {
    name: "移除工具及中断设置",
  });
  expect(current.tools.builtin).toHaveLength(3);
  await user.click(
    within(dialog).getByRole("button", { name: "移除工具与中断设置" }),
  );
  expect(current.tools.builtin).toEqual(["legacy.hidden"]);
  expect(current.execution.interrupt_tools).toEqual(["legacy.hidden"]);
});

it("保留未知项会超过生成上限时禁止全选，移除一项后可选择且不截断旧项", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      Response.json(
        url.includes("agent-tools")
          ? { items: [catalogItem("rules.list")] }
          : { items: [], total: 0 },
      ),
    ),
  );
  let current = defaultConfig();
  current.tools.builtin = Array.from(
    { length: agentToolLimits.maxBuiltins },
    (_, index) => `legacy.${index}`,
  );
  const Harness = selectionHarness(current, (next) => {
    current = next;
  });
  render(<Harness />);
  const user = userEvent.setup();
  const tool = await screen.findByRole("checkbox", { name: "rules.list" });
  expect(tool).toBeDisabled();
  expect(screen.getByRole("button", { name: "全选可用工具" })).toBeDisabled();
  expect(screen.getByText(/全选会超过/)).toBeVisible();
  await user.click(
    screen.getByRole("checkbox", {
      name: "legacy.0（已选择，当前目录不可用）",
    }),
  );
  await user.click(screen.getByRole("button", { name: "全选可用工具" }));
  expect(current.tools.builtin).toHaveLength(agentToolLimits.maxBuiltins);
  expect(current.tools.builtin).toContain("rules.list");
  expect(current.tools.builtin).toContain("legacy.1");
});

it("目录加载及空目录不允许全选，组件禁用时也不修改选择", async () => {
  let finish: (response: Response) => void = () => {};
  const catalog = new Promise<Response>((resolve) => {
    finish = resolve;
  });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      url.includes("agent-tools")
        ? catalog
        : Response.json({ items: [], total: 0 }),
    ),
  );
  const changed = vi.fn();
  const config = defaultConfig();
  config.tools.builtin = [];
  const view = render(<AgentToolFields config={config} onChange={changed} />);
  expect(screen.getByRole("button", { name: "全选可用工具" })).toBeDisabled();
  await act(async () => {
    finish(Response.json({ items: [] }));
    await catalog;
  });
  expect(screen.getByRole("button", { name: "全选可用工具" })).toBeDisabled();
  expect(changed).not.toHaveBeenCalled();
  view.unmount();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      Response.json(
        url.includes("agent-tools")
          ? { items: [catalogItem("rules.list")] }
          : { items: [], total: 0 },
      ),
    ),
  );
  render(<AgentToolFields config={config} onChange={changed} disabled />);
  expect(
    await screen.findByRole("checkbox", { name: "rules.list" }),
  ).toBeDisabled();
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "全选可用工具" }));
  await user.click(screen.getByRole("button", { name: "清空目录内选择" }));
  expect(changed).not.toHaveBeenCalled();
});
