/** 动作错误和普通读取错误分属不同请求生命周期，旧动作不能抑制新查询。 */
import { expect, it, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { useActionQueryFeedback } from "./useActionQueryFeedback";

it("动作刷新失败由确认单报，新分页读取错误立即恢复可见", async () => {
  const reload = vi.fn();
  const previous = vi.fn(async (): Promise<void> => {
    throw new Error("旧分页读取失败");
  });
  const next = vi.fn(async () => undefined);
  const view = renderHook((props) => useActionQueryFeedback(props), {
    initialProps: { error: "旧分页读取失败", reload, reloadAsync: previous },
  });
  await act(async () => {
    await expect(view.result.current.reloadForAction()).rejects.toThrow(
      "旧分页读取失败",
    );
  });
  expect(view.result.current.readError).toBe("");
  view.rerender({ error: "新分页读取失败", reload, reloadAsync: next });
  expect(view.result.current.readError).toBe("新分页读取失败");
  act(() => view.result.current.refresh());
  expect(reload).toHaveBeenCalledTimes(1);
});

it("旧动作迟到失败也不能隐藏已切换查询的错误", async () => {
  let reject: ((cause: Error) => void) | undefined;
  const previous = vi.fn(
    () =>
      new Promise<void>((_, fail) => {
        reject = fail;
      }),
  );
  const next = vi.fn(async () => undefined);
  const reload = vi.fn();
  const view = renderHook((props) => useActionQueryFeedback(props), {
    initialProps: { error: "", reload, reloadAsync: previous },
  });
  const pending = view.result.current.reloadForAction().catch(() => undefined);
  view.rerender({ error: "新读取失败", reload, reloadAsync: next });
  await act(async () => {
    reject?.(new Error("旧读取已取消"));
    await pending;
  });
  expect(view.result.current.readError).toBe("新读取失败");
});
