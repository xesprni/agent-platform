import { chooseSelect } from "../../test-support/select";
/** 基本信息只更新当前草稿，不能改owner或隐式改变提示词契约。 */
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import { AgentBasicFields } from "./AgentBasicFields";
import { defaultConfig } from "./types";
afterEach(cleanup);
it("编辑业务分类和默认策略保留提示词，拥有者只读", async () => {
  const original = defaultConfig();
  original.prompt.input_schema = {
    type: "object",
    required: ["input", "thread_id"],
  };
  original.permissions.policy_ids = ["policy"];
  const changed = vi.fn();
  function Form() {
    const [config, setConfig] = useState(original);
    return (
      <AgentBasicFields
        config={config}
        ownerId="owner"
        visibility="tenant"
        disabled={false}
        onVisibilityChange={vi.fn()}
        onChange={(value) => {
          changed(value);
          setConfig(value);
        }}
      />
    );
  }
  render(<Form />);
  expect(screen.getByLabelText("拥有者")).toHaveAttribute("readonly");
  fireEvent.change(screen.getByLabelText("业务分类"), {
    target: { value: "account.review" },
  });
  await chooseSelect(screen.getByLabelText("默认策略上下文"), "policy");
  expect(changed.mock.lastCall?.[0]).toMatchObject({
    schema_version: 4,
    basic: { scenario: "account.review", default_policy_id: "policy" },
    prompt: original.prompt,
  });
  expect(
    screen.queryByRole("option", { name: "unscoped" }),
  ).not.toBeInTheDocument();
});
it("无编辑权限不能修改基本配置，技术信息仍可查阅", () => {
  render(
    <AgentBasicFields
      config={defaultConfig()}
      ownerId="owner"
      visibility="private"
      disabled
      onVisibilityChange={vi.fn()}
      onChange={vi.fn()}
    />,
  );
  expect(screen.getByLabelText("可见范围")).toBeDisabled();
  expect(screen.getByLabelText("业务分类")).toBeDisabled();
  expect(
    screen.queryByRole("button", { name: /配置兼容信息/ }),
  ).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "技术信息" }));
  expect(screen.getByText(/owner_id/)).toBeVisible();
});
