/** 写入同样遵守条目与序列化大小边界，非法偏好不能破坏已保存选择。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { PolicyWorkspacePreferences } from "./policyWorkspacePreferences";
import { TestStorage } from "../../test-support/storage";

beforeEach(() => vi.stubGlobal("localStorage", new TestStorage()));
afterEach(() => vi.unstubAllGlobals());

it("超长作用域和标识不能写入或覆盖正常选择", () => {
  PolicyWorkspacePreferences.remember("valid", { profileId: "profile" });
  const previous = localStorage.getItem("agent-platform.policy-assistant");
  PolicyWorkspacePreferences.remember("scope".repeat(200), { view: "assistant" });
  PolicyWorkspacePreferences.remember("valid", { profileId: "id".repeat(100) });
  expect(localStorage.getItem("agent-platform.policy-assistant")).toBe(previous);
  expect(PolicyWorkspacePreferences.read("valid").profileId).toBe("profile");
});

it("超过50个工作区时淘汰最早偏好", () => {
  for (let index = 0; index < 51; index += 1) {
    PolicyWorkspacePreferences.remember(`scope-${index}`, { view: "assistant" });
  }
  expect(PolicyWorkspacePreferences.read("scope-0")).toEqual({});
  expect(PolicyWorkspacePreferences.read("scope-50").view).toBe("assistant");
});

it("JSON转义膨胀也不能把有效条目写成超限缓存", () => {
  for (let index = 0; index < 50; index += 1) {
    PolicyWorkspacePreferences.remember(`${index}${"\0".repeat(500)}`, {
      view: "assistant",
    });
  }
  const serialized = localStorage.getItem("agent-platform.policy-assistant");
  expect(serialized?.length).toBeLessThanOrEqual(65536);
  expect(PolicyWorkspacePreferences.read(`0${"\0".repeat(500)}`).view).toBe(
    "assistant",
  );
});
