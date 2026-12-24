// @vitest-environment node
/** 对实际传给开发服务器的规则验证匹配边界和代理前的原始路径。 */
import { expect, it } from "vitest";
import { platformProxy } from "./platform-proxy.mjs";

const rules = platformProxy("http://localhost");
function match(url) {
  return Object.entries(rules).find(([key]) => new RegExp(key).test(url))?.[1];
}

it.each(["/admin/platform", "/rpc-api/platform"])(
  "%s 仅转发合法路径，拒绝相近前缀、大小写变体与穿越",
  (prefix) => {
    expect(match(prefix)).toBeDefined();
    expect(match(prefix + "-extra/a")).toBeUndefined();
    expect(match(prefix.toUpperCase() + "/agent-cli")).toBeUndefined();
    const url = prefix + "/items/a.b?next=../x%2F";
    expect(match(url).bypass({ url })).toBeUndefined();
    expect(!!match(url).ws).toBe(prefix.startsWith("/rpc-api/"));
    for (const path of [
      "/../other", "/path/..", "/..?", "/.%2E/x", "/%2e%2e%2f",
      "/a%2F..%2Fb", "/..\\x", "/%252e%252e/y", "/a%5c..%5cb",
    ]) {
      const url = prefix + path;
      expect(match(url).bypass({ url })).toBe(false);
    }
  },
);
