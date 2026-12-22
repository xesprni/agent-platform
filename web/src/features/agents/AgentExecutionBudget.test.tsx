/** 宽松预算只应用到本地草稿，不改变资源授权、并发和人工确认。 */
import { useState } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { agentBudgetLimits } from "../../api/generated/agentBudgetLimits";
import { AgentExecutionFields } from "./AgentExecutionFields";
import { agentConfigSchema, defaultConfig, type AgentConfig } from "./types";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const relaxedExecution = {
  timeout_seconds: null,
  max_model_calls: 10000,
  max_tool_calls: 100000,
  max_tokens: 1000000000,
};

function mountBudget(disabled = false) {
  const config = defaultConfig();
  config.execution = {
    ...config.execution,
    timeout_seconds: 120,
    max_model_calls: 10,
    max_tool_calls: 20,
    max_tokens: 32000,
    max_concurrency: 3,
    interrupt_tools: ["rules.list"],
  };
  config.tools.builtin = ["rules.list"];
  config.permissions.policy_ids = ["policy-selected"];
  const original = structuredClone(config);
  let current: AgentConfig = config;
  const changed = vi.fn();
  const fetcher = vi.fn(async (url: string) =>
    Response.json(
      url.includes("agent-tools")
        ? {
            items: [
              {
                name: "rules.list",
                wire_name: "rules_list",
                description: "策略目录",
                input_schema: {},
                required_permissions: ["read"],
                available: true,
                forced_interrupt: false,
                analysis_allowed: true,
                side_effect: false,
                family: "rules",
              },
            ],
          }
        : { items: [], total: 0 },
    ),
  );
  vi.stubGlobal("fetch", fetcher);
  function Harness() {
    const [value, setValue] = useState(config);
    return (
      <AgentExecutionFields
        config={value}
        disabled={disabled}
        onChange={(next) => {
          current = next;
          changed(next);
          setValue(next);
        }}
      />
    );
  }
  render(<Harness />);
  return { read: () => current, original, changed };
}

it("新建默认宽松；历史值原样展示，主动采用后只修改四项预算", async () => {
  expect(defaultConfig().execution).toMatchObject(relaxedExecution);
  const { read, original } = mountBudget();
  expect(screen.getByLabelText("单次运行总时限（秒）")).toHaveValue(120);
  expect(screen.getByLabelText("单次运行总预算（token）")).toHaveValue(32000);
  await userEvent.click(screen.getByRole("button", { name: "采用宽松预算" }));
  expect(read()).toEqual({
    ...original,
    execution: { ...original.execution, ...relaxedExecution },
  });
  expect(screen.getByRole("button", { name: "采用宽松预算" })).toBeDisabled();
  expect(screen.getByLabelText("单次运行总时限（秒）")).toHaveValue(null);
  expect(screen.getByLabelText("单次运行总时限（秒）")).toHaveAttribute(
    "max",
    "86400",
  );
  expect(screen.getByLabelText("单次运行总预算（token）")).toHaveValue(
    1000000000,
  );
});

it("宽松预算可继续手工调整；只读时采用、输入和可选中断都禁用", async () => {
  const { read } = mountBudget();
  fireEvent.change(screen.getByLabelText("模型调用上限（次）"), {
    target: { value: "8000" },
  });
  expect(read().execution.max_model_calls).toBe(8000);
  cleanup();
  const locked = mountBudget(true);
  expect(screen.getByRole("button", { name: "采用宽松预算" })).toBeDisabled();
  expect(screen.getByLabelText("单次运行总时限（秒）")).toBeDisabled();
  expect(await screen.findByLabelText("rules.list（可选）")).toBeDisabled();
  expect(locked.changed).not.toHaveBeenCalled();
});

it.each(Object.keys(relaxedExecution) as (keyof typeof relaxedExecution)[])(
  "%s采用协议边界校验，拒绝超限、零值和小数，不丢失历史有效值",
  (key) => {
    const config = defaultConfig();
    expect(agentConfigSchema.safeParse(config).success).toBe(true);
    config.execution[key] = agentBudgetLimits.execution[key].maximum + 1;
    expect(agentConfigSchema.safeParse(config).success).toBe(false);
    config.execution[key] = 0;
    expect(agentConfigSchema.safeParse(config).success).toBe(false);
    config.execution[key] = agentBudgetLimits.execution[key].minimum + 0.5;
    expect(agentConfigSchema.safeParse(config).success).toBe(false);
  },
);
