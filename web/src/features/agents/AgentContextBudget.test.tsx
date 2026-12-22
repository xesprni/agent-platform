/** 自动模式与显式阈值双向切换，不能把空白转换为0或丢失历史值。 */
import { useState } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { AgentMemoryFields } from "./AgentMemoryFields";
import { agentConfigSchema, defaultConfig, type AgentConfig } from "./types";

afterEach(cleanup);

it("新建默认自动并允许两次重试，旧显式阈值可清空或重新填写", () => {
  const created = defaultConfig();
  expect(created.memory.context_token_budget).toBeNull();
  expect(created.model.retry.max_retries).toBe(2);
  const changed = vi.fn();
  const initial = {
    ...created,
    memory: { ...created.memory, context_token_budget: 16000 },
  };
  function Harness() {
    const [config, setConfig] = useState<AgentConfig>(initial);
    return (
      <AgentMemoryFields
        config={config}
        onChange={(value) => {
          changed(agentConfigSchema.parse(value));
          setConfig(value);
        }}
      />
    );
  }
  render(<Harness />);
  const input = screen.getByLabelText("上下文输入预算（token）");
  expect(input).toHaveValue(16000);
  fireEvent.change(input, { target: { value: "" } });
  expect(input).toHaveValue(null);
  expect(input).toHaveAttribute("placeholder", "自动（跟随模型窗口）");
  expect(changed.mock.lastCall?.[0].memory.context_token_budget).toBeNull();
  fireEvent.change(input, { target: { value: "32000" } });
  expect(changed.mock.lastCall?.[0].memory.context_token_budget).toBe(32000);
});
