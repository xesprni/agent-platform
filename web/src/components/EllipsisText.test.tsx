import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { EllipsisText } from "./EllipsisText";
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.useRealTimers();
});
it("截断文本只在交互时测量，键盘聚焦与悬停都按真实溢出显示全文", () => {
  vi.useFakeTimers();
  const width = vi
    .spyOn(HTMLElement.prototype, "scrollWidth", "get")
    .mockReturnValue(50);
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(100);
  render(<EllipsisText text="完整说明" />);
  const text = screen.getByText("完整说明");
  expect(width).not.toHaveBeenCalled();
  fireEvent.mouseEnter(text);
  act(() => vi.advanceTimersByTime(350));
  expect(screen.queryByRole("tooltip")).toBeNull();
  width.mockReturnValue(150);
  fireEvent.focus(text);
  act(() => vi.advanceTimersByTime(350));
  expect(screen.getByRole("tooltip")).toHaveTextContent("完整说明");
  fireEvent.blur(text);
  expect(screen.queryByRole("tooltip")).toBeNull();
});
