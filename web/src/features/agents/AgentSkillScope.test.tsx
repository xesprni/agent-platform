/** Skill 管理范围控件明确区分空选与当前租户授权，不从目录推导权限。 */
import { useState } from "react";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { chooseSelect } from "../../test-support/select";
import { AgentResourcePermissions } from "./AgentResourcePermissions";
import { defaultConfig, type AgentConfig } from "./types";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
function mount(disabled = false, skillEnabled = true) {
  let current = defaultConfig();
  const changed = vi.fn();
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({
        items: [
          { id: "skill-1", name: "合成Skill 管理", enabled: skillEnabled },
        ],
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

it("选择Skill 管理只改变明确的selected范围，切换tenant明确清空Skill 管理标识", async () => {
  const { read } = mount();
  const region = await screen.findByRole("region", { name: "Skill 管理权限" });
  await userEvent.click(await within(region).findByLabelText("合成Skill 管理"));
  expect(read().permissions.skill_scope).toEqual({
    mode: "selected",
    skill_ids: ["skill-1"],
  });
  await chooseSelect(
    screen.getByLabelText("Skill 管理范围"),
    "当前租户全部 Skill（含新建）",
  );
  expect(read().permissions.skill_scope).toEqual({
    mode: "tenant",
    skill_ids: [],
  });
  expect(
    screen.queryByRole("region", { name: "Skill 管理权限" }),
  ).not.toBeInTheDocument();
});

it("禁用范围控件时目录可以读取但不能改变授权", async () => {
  const { changed } = mount(true);
  const region = await screen.findByRole("region", { name: "Skill 管理权限" });
  const checkbox = await within(region).findByLabelText("合成Skill 管理");
  expect(checkbox).toBeDisabled();
  expect(screen.getByLabelText("Skill 管理范围")).toBeDisabled();
  await userEvent.click(checkbox);
  expect(changed).not.toHaveBeenCalled();
});

it("管理范围不改变运行技能绑定", async () => {
  const { read } = mount();
  const before = structuredClone(read().skills);
  const region = await screen.findByRole("region", { name: "Skill 管理权限" });
  await userEvent.click(await within(region).findByLabelText("合成Skill 管理"));
  expect(read().skills).toEqual(before);
});

it("可授予停用 Skill 的管理权限以便重新启用", async () => {
  const { read } = mount(false, false);
  const region = await screen.findByRole("region", { name: "Skill 管理权限" });
  const item = await within(region).findByLabelText("合成Skill 管理（已停用）");
  expect(item).not.toBeDisabled();
  await userEvent.click(item);
  expect(read().permissions.skill_scope?.skill_ids).toEqual(["skill-1"]);
});
