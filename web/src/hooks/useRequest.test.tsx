/** await 刷新契约：错误可被确认框捕获，过期/卸载请求不能覆盖当前对象。 */
import { act, renderHook, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { useRequest } from "./useRequest";
it("reloadAsync 等待权威数据并向调用方传播失败，保留原数据显示错误", async () => {
  const load = vi.fn(async () => "revision-1");
  const { result, unmount } = renderHook(() => useRequest(load));
  await waitFor(() => expect(result.current.data).toBe("revision-1"));
  load.mockRejectedValueOnce(new Error("刷新失败"));
  await act(async () => {
    await expect(result.current.reloadAsync()).rejects.toThrow("刷新失败");
  });
  expect(result.current.data).toBe("revision-1");
  expect(result.current.error).toBe("刷新失败");
  load.mockResolvedValueOnce("revision-2");
  await act(async () => {
    await result.current.reloadAsync();
  });
  expect(result.current.data).toBe("revision-2");
  unmount();
});
it("切换查询使前一对象的迟到响应失效", async () => {
  let finish: ((value: string) => void) | undefined;
  const oldLoad = vi.fn(
    () =>
      new Promise<string>((resolve) => {
        finish = resolve;
      }),
  );
  const newLoad = vi.fn(async () => "new-object");
  const { result, rerender, unmount } = renderHook(
    ({ load }: { load: (signal: AbortSignal) => Promise<string> }) =>
      useRequest(load),
    { initialProps: { load: oldLoad } },
  );
  rerender({ load: newLoad });
  await waitFor(() => expect(result.current.data).toBe("new-object"));
  await act(async () => {
    finish?.("old-object");
  });
  expect(result.current.data).toBe("new-object");
  unmount();
});
it("旧动作的迟到刷新不能重新读取旧对象或中止新对象请求", async () => {
  const oldLoad = vi.fn(async (signal: AbortSignal) => { void signal; return "old-object"; });
  let finish: ((value: string) => void) | undefined;
  let newSignal: AbortSignal | undefined;
  const newLoad = vi.fn((signal: AbortSignal) => {
    newSignal = signal;
    return new Promise<string>((resolve) => {
      finish = resolve;
    });
  });
  const { result, rerender, unmount } = renderHook(
    ({ load }: { load: (signal: AbortSignal) => Promise<string> }) =>
      useRequest(load),
    { initialProps: { load: oldLoad } },
  );
  await waitFor(() => expect(result.current.data).toBe("old-object"));
  const oldReload = result.current.reloadAsync;
  rerender({ load: newLoad });
  await expect(oldReload()).rejects.toMatchObject({ name: "AbortError" });
  expect(oldLoad).toHaveBeenCalledTimes(1);
  expect(newSignal?.aborted).toBe(false);
  await act(async () => finish?.("new-object"));
  expect(result.current.data).toBe("new-object");
  unmount();
});
it("卸载后保存的刷新回调拒绝重新启动请求", async () => {
  const load = vi.fn(async () => "object");
  const { result, unmount } = renderHook(() => useRequest(load));
  await waitFor(() => expect(result.current.data).toBe("object"));
  const reload = result.current.reloadAsync;
  unmount();
  await expect(reload()).rejects.toMatchObject({ name: "AbortError" });
  expect(load).toHaveBeenCalledTimes(1);
});
