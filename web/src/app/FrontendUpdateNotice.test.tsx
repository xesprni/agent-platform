/** 用真实 Toast 验证发布切换时的提醒、去重和请求生命周期。 */
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ToastProvider } from "../components/Toast";
import { FrontendUpdateNotice } from "./FrontendUpdateNotice";
import { consoleBuildMetaName } from "./buildIdentity";

const currentBuild = "a".repeat(64);
const nextBuild = "b".repeat(64);
const laterBuild = "c".repeat(64);
const checkIntervalMs = 5 * 60_000;
const request = vi.fn<typeof fetch>();

function entryResponse(build?: string): Response {
  const meta = build
    ? `<meta name="${consoleBuildMetaName}" content="${build}">`
    : "";
  return new Response(
    `<!doctype html><html><head>${meta}</head><body></body></html>`,
    {
      headers: { "Content-Type": "text/html; charset=utf-8" },
    },
  );
}

function mount() {
  return render(
    <ToastProvider>
      <FrontendUpdateNotice />
    </ToastProvider>,
  );
}

function advance(ms = checkIntervalMs) {
  return act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

const refreshAction = () => screen.queryByRole("button", { name: "刷新页面" });

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("fetch", request.mockReset());
  vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  const meta = document.createElement("meta");
  meta.name = consoleBuildMetaName;
  meta.content = currentBuild;
  document.head.append(meta);
});

afterEach(() => {
  cleanup();
  document.head.querySelector(`meta[name="${consoleBuildMetaName}"]`)?.remove();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it("初始同版静默，更新提示可保留到关闭，同一发布不重复提醒", async () => {
  let deployedBuild = currentBuild;
  request.mockImplementation(async () => entryResponse(deployedBuild));
  mount();
  await advance(0);
  expect(request).toHaveBeenCalledOnce();
  expect(refreshAction()).toBeNull();

  deployedBuild = nextBuild;
  await advance();
  expect(refreshAction()).toBeVisible();
  await advance(30_000);
  expect(refreshAction()).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "关闭提示" }));
  await advance();
  expect(refreshAction()).toBeNull();

  deployedBuild = laterBuild;
  await advance();
  expect(refreshAction()).toBeVisible();
  deployedBuild = currentBuild;
  await advance();
  expect(refreshAction()).toBeNull();
});

it("后台暂停检查，回到前台后核验最新构建", async () => {
  const visibility = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
  request.mockImplementation(async () => entryResponse(nextBuild));
  mount();
  await advance();
  expect(request).not.toHaveBeenCalled();
  visibility.mockReturnValue(false);
  fireEvent(document, new Event("visibilitychange"));
  await advance(0);
  expect(request).toHaveBeenCalledOnce();
  expect(refreshAction()).toBeVisible();
});

it("网络失败、缺失或非法版本不会误报，下次成功检查仍可提示", async () => {
  request
    .mockRejectedValueOnce(new TypeError("网络连接中断"))
    .mockResolvedValueOnce(entryResponse())
    .mockResolvedValueOnce(entryResponse("invalid"))
    .mockResolvedValueOnce(entryResponse(nextBuild));
  mount();
  await advance(0);
  expect(screen.queryByRole("alert")).toBeNull();
  expect(refreshAction()).toBeNull();
  await advance();
  expect(refreshAction()).toBeNull();
  await advance();
  expect(refreshAction()).toBeNull();
  await advance();
  expect(refreshAction()).toBeVisible();
});

it("没有本地构建标识时不请求静态入口", async () => {
  document.head.querySelector(`meta[name="${consoleBuildMetaName}"]`)?.remove();
  mount();
  await advance();
  expect(request).not.toHaveBeenCalled();
});

it("检查期间回到前台不会发起并发请求，卸载取消在途请求并停止后续检测", async () => {
  request.mockImplementation(() => new Promise<Response>(() => {}));
  const view = mount();
  const signal = request.mock.calls[0]?.[1]?.signal;
  expect(signal?.aborted).toBe(false);
  fireEvent(document, new Event("visibilitychange"));
  expect(request).toHaveBeenCalledOnce();
  view.unmount();
  expect(signal?.aborted).toBe(true);
  fireEvent(document, new Event("visibilitychange"));
  await advance();
  expect(request).toHaveBeenCalledOnce();
});
