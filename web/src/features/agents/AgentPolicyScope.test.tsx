/** 策略维护与历史范围分别授权；组件测试不作为真实服务端权限证据。 */
import { useState } from "react";
import {
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { agentToolLimits } from "../../api/generated/agentToolLimits";
import { chooseSelect, readSelectedValue } from "../../test-support/select";
import { AgentDefaultPolicyField } from "./AgentDefaultPolicyField";
import { AgentResourcePermissions } from "./AgentResourcePermissions";
import { agentConfigSchema, defaultConfig, type AgentConfig } from "./types";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function mountScope(disabled = false) {
  let current = defaultConfig();
  delete current.permissions.policy_scope;
  current.permissions.policy_ids = ["policy-old"];
  const changed = vi.fn();
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({
        items: [{ id: "policy-next", name: "合成策略" }],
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

it("旧配置按指定策略显示；切换tenant保留历史授权，切回selected不扩大ID", async () => {
  const { read } = mountScope();
  expect(readSelectedValue(screen.getByLabelText("策略维护范围"))).toBe(
    "selected",
  );
  await chooseSelect(
    screen.getByLabelText("策略维护范围"),
    "当前租户全部策略（含新建）",
  );
  expect(read().permissions).toMatchObject({
    policy_scope: "tenant",
    policy_ids: ["policy-old"],
  });
  const region = screen.getByRole("region", { name: "策略权限" });
  expect(
    within(region).getByRole("heading", { name: "允许分析历史的策略" }),
  ).toBeVisible();
  await userEvent.click(await within(region).findByLabelText("合成策略"));
  expect(read().permissions.policy_ids).toEqual(["policy-old", "policy-next"]);
  await chooseSelect(screen.getByLabelText("策略维护范围"), "仅指定策略");
  expect(read().permissions).toMatchObject({
    policy_scope: "selected",
    policy_ids: ["policy-old", "policy-next"],
  });
});

it("无编辑权限时范围与历史选择不可修改", async () => {
  const { changed } = mountScope(true);
  expect(screen.getByLabelText("策略维护范围")).toBeDisabled();
  const region = screen.getByRole("region", { name: "策略权限" });
  const checkbox = await within(region).findByLabelText("合成策略");
  expect(checkbox).toBeDisabled();
  await userEvent.click(checkbox);
  expect(changed).not.toHaveBeenCalled();
});

it("tenant默认策略按真实页容量读取，翻页保留当前选择且不更改历史授权", async () => {
  let current = defaultConfig();
  current.permissions.policy_scope = "tenant";
  current.permissions.policy_ids = ["history-only"];
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const second = String(input).includes("offset=25");
    return Response.json({
      items: [
        {
          id: second ? "policy-b" : "policy-a",
          name: second ? "策略乙" : "策略甲",
        },
      ],
      total: 30,
    });
  });
  vi.stubGlobal("fetch", fetcher);
  function Harness() {
    const [config, setConfig] = useState(current);
    return (
      <AgentDefaultPolicyField
        config={config}
        disabled={false}
        onChange={(next) => {
          current = next;
          setConfig(next);
        }}
      />
    );
  }
  render(<Harness />);
  await chooseSelect(
    screen.getByLabelText("默认策略上下文"),
    "策略甲 · policy-a",
  );
  await userEvent.click(screen.getByRole("button", { name: "下一页" }));
  await waitFor(() =>
    expect(
      fetcher.mock.calls.some(([url]) =>
        String(url).includes("offset=25&limit=25"),
      ),
    ).toBe(true),
  );
  expect(readSelectedValue(screen.getByLabelText("默认策略上下文"))).toBe(
    "policy-a",
  );
  await chooseSelect(
    screen.getByLabelText("默认策略上下文"),
    "策略乙 · policy-b",
  );
  expect(current.basic.default_policy_id).toBe("policy-b");
  expect(current.permissions.policy_ids).toEqual(["history-only"]);
});

it("旧配置省略范围仍合法，工具及额外中断数量服从同一生成约束", () => {
  const config = defaultConfig();
  delete config.permissions.policy_scope;
  expect(agentConfigSchema.safeParse(config).success).toBe(true);
  config.tools.builtin = Array.from(
    { length: agentToolLimits.maxBuiltins },
    (_, index) => `tool-${index}`,
  );
  config.execution.interrupt_tools = [...config.tools.builtin];
  expect(agentConfigSchema.safeParse(config).success).toBe(true);
  config.tools.builtin.push("overflow");
  expect(agentConfigSchema.safeParse(config).success).toBe(false);
  config.tools.builtin.pop();
  config.execution.interrupt_tools.push("overflow");
  expect(agentConfigSchema.safeParse(config).success).toBe(false);
});
