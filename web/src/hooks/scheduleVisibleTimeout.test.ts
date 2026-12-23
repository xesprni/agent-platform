import { afterEach, expect, it, vi } from "vitest";
import { scheduleVisibleTimeout } from "./scheduleVisibleTimeout";
afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});
it("后台暂停一次性轮询，恢复仅触发一次且取消后不再调度", () => {
  vi.useFakeTimers();
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  const update = vi.fn();
  const visibility = (value: boolean) => {
    hidden.mockReturnValue(value);
    document.dispatchEvent(new Event("visibilitychange"));
  };
  const cancel = scheduleVisibleTimeout(update, 1000);
  visibility(true);
  vi.advanceTimersByTime(5000);
  expect(update).not.toHaveBeenCalled();
  visibility(false);
  visibility(false);
  vi.advanceTimersByTime(5000);
  expect(update).toHaveBeenCalledOnce();
  cancel();
  visibility(true);
  const stop = scheduleVisibleTimeout(update, 1000);
  stop();
  visibility(false);
  expect(update).toHaveBeenCalledOnce();
});
