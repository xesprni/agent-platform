/** 提示延迟与焦点所有权独立验证，不依赖墙钟等待。 */
import { afterEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { Tooltip } from "./Tooltip";
import { OverlayActivityScope } from "./overlay/ModalSurface";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it("工作视图停用取消迟到提示和点击，恢复后不重开旧提示", () => {
  vi.useFakeTimers();
  const content = (active: boolean) => (
    <OverlayActivityScope active={active}>
      <Tooltip content="设置说明" clickToToggle>
        <button>设置帮助</button>
      </Tooltip>
    </OverlayActivityScope>
  );
  const view = render(content(true));
  const trigger = screen.getByRole("button", { name: "设置帮助" });
  fireEvent.mouseEnter(trigger);
  act(() => vi.advanceTimersByTime(200));
  view.rerender(content(false));
  fireEvent.mouseEnter(trigger);
  fireEvent.click(trigger);
  act(() => vi.advanceTimersByTime(1000));
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  view.rerender(content(true));
  act(() => vi.advanceTimersByTime(1000));
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  fireEvent.mouseEnter(trigger);
  act(() => vi.advanceTimersByTime(300));
  expect(screen.getByRole("tooltip")).toBeVisible();
  view.rerender(content(false));
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  view.rerender(content(true));
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
});

it("悬停和焦点均在300ms后显示，保留已有说明且不抢焦点", () => {
  vi.useFakeTimers();
  render(
    <>
      <span id="hint">已有说明</span>
      <Tooltip content="刷新证据">
        <button aria-describedby="hint">刷新</button>
      </Tooltip>
      <button>其它操作</button>
    </>,
  );
  const trigger = screen.getByRole("button", { name: "刷新" });
  const other = screen.getByRole("button", { name: "其它操作" });
  other.focus();
  fireEvent.mouseEnter(trigger);
  act(() => vi.advanceTimersByTime(299));
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  act(() => vi.advanceTimersByTime(1));
  expect(screen.getByRole("tooltip")).toHaveTextContent("刷新证据");
  expect(other).toHaveFocus();
  expect(trigger).toHaveAccessibleDescription("已有说明 刷新证据");
  fireEvent.mouseLeave(trigger);
  act(() => trigger.focus());
  act(() => vi.advanceTimersByTime(299));
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  act(() => vi.advanceTimersByTime(1));
  expect(screen.getByRole("tooltip")).toBeVisible();
  fireEvent.keyDown(trigger, { key: "Escape" });
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  expect(trigger).toHaveFocus();
  expect(trigger).toHaveAccessibleDescription("已有说明");
});

it("离开与卸载取消尚未显示的提示，不留下迟到portal", () => {
  vi.useFakeTimers();
  const view = render(
    <Tooltip content="刷新证据">
      <button>刷新</button>
    </Tooltip>,
  );
  const trigger = screen.getByRole("button", { name: "刷新" });
  fireEvent.mouseEnter(trigger);
  act(() => vi.advanceTimersByTime(200));
  fireEvent.mouseLeave(trigger);
  act(() => vi.advanceTimersByTime(300));
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  fireEvent.mouseEnter(trigger);
  view.unmount();
  act(() => vi.advanceTimersByTime(300));
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
});
