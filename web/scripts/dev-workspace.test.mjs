// @vitest-environment node
/** 模拟卷和目录身份变化，不卸载真实卷，也不向运行中的开发服务发信号。 */
import { copyFileSync, mkdtempSync, rmSync, statSync } from "node:fs";
import { stat } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { guardDevWorkspace } from "./dev-workspace.mjs";

vi.mock("node:fs", () => ({
  statSync: vi.fn(),
  mkdtempSync: vi.fn(),
  copyFileSync: vi.fn(),
  rmSync: vi.fn(),
}));
vi.mock("node:fs/promises", () => ({ stat: vi.fn() }));

const local = { dev: 1, ino: 10 };
const mounted = { dev: 2, ino: 20 };
const root = process.cwd();

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubEnv("ESBUILD_BINARY_PATH", undefined);
  statSync.mockImplementation((path) => (path === tmpdir() ? local : mounted));
  stat.mockResolvedValue(mounted);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

it("同卷开发不复制程序，也不启动定时检查", () => {
  statSync.mockReturnValue(local);
  const resolve = vi.fn();
  guardDevWorkspace(resolve);
  expect(resolve).not.toHaveBeenCalled();
  expect(vi.getTimerCount()).toBe(0);
});

it("本地已有的程序无需复制，工作卷未响应时不积压检查", async () => {
  statSync.mockImplementation((path) => (path === root ? mounted : local));
  stat.mockReturnValueOnce(new Promise(() => {}));
  guardDevWorkspace(() => "local-esbuild");
  await vi.advanceTimersToNextTimerAsync();
  expect(copyFileSync).not.toHaveBeenCalled();
  expect(stat).toHaveBeenCalledOnce();
  expect(vi.getTimerCount()).toBe(0);
});

it("独立卷使用本次进程的程序副本，退出时仅回收该目录", () => {
  const directory = join(tmpdir(), "agent-platform-dev-example");
  mkdtempSync.mockReturnValue(directory);
  const once = vi.spyOn(process, "once").mockReturnValue(process);
  guardDevWorkspace(() => "mounted-esbuild");
  const copy = join(directory, "esbuild");
  expect(copyFileSync).toHaveBeenCalledWith("mounted-esbuild", copy);
  expect(process.env.ESBUILD_BINARY_PATH).toBe(copy);
  const cleanup = once.mock.calls.find(([name]) => name === "exit")?.[1];
  cleanup();
  expect(rmSync).toHaveBeenCalledWith(directory, {
    recursive: true,
    force: true,
  });
});

it.each([
  ["目录消失", root, undefined],
  ["路径相同但目录已替换", root, { ...mounted, ino: mounted.ino + 1 }],
  ["同一目录号位于其他卷", root, { ...mounted, dev: mounted.dev + 1 }],
  ["路径已恢复但旧工作目录失效", ".", undefined],
])("%s 时停止开发服务，保留自定义二进制路径", async (_, target, changed) => {
  vi.stubEnv("ESBUILD_BINARY_PATH", "custom-esbuild");
  const exit = vi.spyOn(process, "exit").mockImplementation(() => {});
  vi.spyOn(console, "error").mockImplementation(() => {});
  const resolve = vi.fn();
  guardDevWorkspace(resolve);
  await vi.advanceTimersToNextTimerAsync();
  expect(exit).not.toHaveBeenCalled();
  expect(resolve).not.toHaveBeenCalled();
  expect(process.env.ESBUILD_BINARY_PATH).toBe("custom-esbuild");

  stat.mockImplementation(async (path) => {
    if (path !== target) return mounted;
    if (!changed) throw new Error("目录不可用");
    return changed;
  });
  await vi.advanceTimersToNextTimerAsync();
  expect(exit).toHaveBeenCalledWith(1);
  expect(vi.getTimerCount()).toBe(0);
});
