/** 自动预览只保留当前指纹的一次请求；关闭、变更和迟到响应不污染结果。 */
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, renderHook } from "@testing-library/react";
import { useConfigPreview } from "./useConfigPreview";
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it("首次自动加载、变更300ms合并、取消旧请求并忽略迟到值", async () => {
  vi.useFakeTimers();
  const resolvers: ((value: string) => void)[] = [];
  const signals: AbortSignal[] = [];
  const load = vi.fn((signal: AbortSignal) => {
    signals.push(signal);
    return new Promise<string>((resolve) => resolvers.push(resolve));
  });
  const { result, rerender, unmount } = renderHook(
    ({ fingerprint }) => useConfigPreview({ fingerprint, load }),
    { initialProps: { fingerprint: "first" } },
  );
  await act(async () => vi.advanceTimersByTime(0));
  expect(load).toHaveBeenCalledOnce();
  rerender({ fingerprint: "second" });
  expect(signals[0].aborted).toBe(true);
  await act(async () => resolvers[0]("旧结果"));
  expect(result.current.value).toBeUndefined();
  await act(async () => vi.advanceTimersByTime(299));
  expect(load).toHaveBeenCalledOnce();
  await act(async () => vi.advanceTimersByTime(1));
  await act(async () => resolvers[1]("新结果"));
  expect(result.current.value).toBe("新结果");
  unmount();
  expect(signals[1].aborted).toBe(true);
});

it("等价指纹新load引用不重复读取，失败可显式重试", async () => {
  vi.useFakeTimers();
  const load = vi
    .fn()
    .mockRejectedValueOnce(new Error("读取失败"))
    .mockResolvedValue("完成");
  const { result, rerender } = renderHook(() =>
    useConfigPreview({ fingerprint: "same", load: (signal) => load(signal) }),
  );
  await act(async () => vi.advanceTimersByTime(0));
  expect(result.current.error).toBe("读取失败");
  rerender();
  await act(async () => vi.advanceTimersByTime(500));
  expect(load).toHaveBeenCalledOnce();
  act(() => result.current.retry());
  await act(async () => vi.advanceTimersByTime(0));
  expect(result.current.value).toBe("完成");
  expect(result.current.error).toBe("");
});

it("同一指纹被禁用时首个渲染也不暴露旧预览", async () => {
  vi.useFakeTimers();
  const observed: (string | undefined)[] = [];
  const load = vi.fn(async (): Promise<string> => "已读取配置");
  const { rerender } = renderHook(
    ({ enabled }) => {
      const preview = useConfigPreview({ fingerprint: "same", enabled, load });
      observed.push(preview.value);
      return preview;
    },
    { initialProps: { enabled: true } },
  );
  await act(async () => vi.advanceTimersByTime(0));
  expect(observed).toContain("已读取配置");
  observed.length = 0;
  rerender({ enabled: false });
  expect(observed.length).toBeGreaterThan(0);
  expect(observed.every((value) => value === undefined)).toBe(true);
  expect(load).toHaveBeenCalledOnce();
});
