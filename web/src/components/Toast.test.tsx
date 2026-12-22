/** 成功反馈有界、可暂停，且Provider销毁不跨身份遗留。 */
import { afterEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { ToastProvider, useToast } from "./Toast";
import { HelpTip } from "./HelpTip";
import { FormDialog } from "./overlay/FormDialog";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

function Actions() {
  const toast = useToast();
  return (
    <>
      <button onClick={() => toast.notify("已复制")}>复制</button>
      <button onClick={() => toast.notify("已保存")}>保存</button>
      <button onClick={() => toast.notify("已更新")}>更新</button>
      <button onClick={() => toast.notify("已完成")}>完成</button>
    </>
  );
}

it("连续同类反馈去重且最多展示三条，不抢来源焦点", () => {
  render(
    <ToastProvider>
      <Actions />
    </ToastProvider>,
  );
  const copy = screen.getByRole("button", { name: "复制" });
  copy.focus();
  fireEvent.click(copy);
  fireEvent.click(copy);
  expect(screen.getAllByRole("status")).toHaveLength(1);
  expect(copy).toHaveFocus();
  for (const name of ["保存", "更新", "完成"])
    fireEvent.click(screen.getByRole("button", { name }));
  expect(screen.getAllByRole("status")).toHaveLength(3);
  expect(screen.queryByText("已复制")).not.toBeInTheDocument();
});

it("未交互的反馈三秒自动关闭，来源焦点保持不变", () => {
  vi.useFakeTimers();
  render(
    <ToastProvider>
      <Actions />
    </ToastProvider>,
  );
  const copy = screen.getByRole("button", { name: "复制" });
  copy.focus();
  fireEvent.click(copy);
  act(() => vi.advanceTimersByTime(2999));
  expect(screen.getByRole("status")).toHaveTextContent("已复制");
  act(() => vi.advanceTimersByTime(1));
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
  expect(copy).toHaveFocus();
});

it("悬停暂停剩余时长，离开继续计时，身份Provider更换立即清理", () => {
  vi.useFakeTimers();
  const view = render(
    <ToastProvider key="one">
      <Actions />
    </ToastProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "保存" }));
  act(() => vi.advanceTimersByTime(1000));
  const toast = screen.getByRole("status");
  fireEvent.mouseEnter(toast);
  act(() => vi.advanceTimersByTime(5000));
  expect(toast).toBeVisible();
  fireEvent.mouseLeave(toast);
  act(() => vi.advanceTimersByTime(1999));
  expect(toast).toBeVisible();
  act(() => vi.advanceTimersByTime(1));
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "复制" }));
  view.rerender(
    <ToastProvider key="two">
      <Actions />
    </ToastProvider>,
  );
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
});

it("键盘聚焦关闭动作暂停计时，焦点离开后只继续剩余时长", () => {
  vi.useFakeTimers();
  render(
    <ToastProvider>
      <Actions />
    </ToastProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "保存" }));
  act(() => vi.advanceTimersByTime(1000));
  act(() => screen.getByRole("button", { name: "关闭提示" }).focus());
  act(() => vi.advanceTimersByTime(5000));
  expect(screen.getByRole("status")).toBeVisible();
  act(() => screen.getByRole("button", { name: "保存" }).focus());
  act(() => vi.advanceTimersByTime(1999));
  expect(screen.getByRole("status")).toBeVisible();
  act(() => vi.advanceTimersByTime(1));
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
});

it("帮助图标支持点击、键盘Escape和外部点击关闭", () => {
  render(
    <>
      <HelpTip label="了解工具并发">一次运行同时执行的工具数量。</HelpTip>
      <button>其他</button>
    </>,
  );
  const help = screen.getByRole("button", { name: "了解工具并发" });
  fireEvent.click(help);
  expect(screen.getByRole("tooltip")).toHaveTextContent("同时执行");
  fireEvent.keyDown(help, { key: "Escape" });
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  fireEvent.click(help);
  fireEvent.pointerDown(screen.getByRole("button", { name: "其他" }));
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
});

it("模态内复制反馈位于活动模态内，关闭后回到页面且不绕过inert", () => {
  vi.useFakeTimers();
  const content = (open: boolean) => (
    <ToastProvider>
      <FormDialog title="配置" open={open} onClose={() => undefined}>
        <Actions />
      </FormDialog>
    </ToastProvider>
  );
  const view = render(content(true));
  fireEvent.click(screen.getByRole("button", { name: "复制" }));
  expect(screen.getByRole("status").closest('[role="dialog"]')).toBe(
    screen.getByRole("dialog", { name: "配置" }),
  );
  expect(
    screen.getByRole("status").closest('[inert],[aria-hidden="true"]'),
  ).toBeNull();
  act(() => vi.advanceTimersByTime(1000));
  view.rerender(content(false));
  expect(screen.getByRole("status").closest('[role="dialog"]')).toBeNull();
  expect(
    screen.getByRole("status").closest('[inert],[aria-hidden="true"]'),
  ).toBeNull();
  act(() => vi.advanceTimersByTime(1999));
  expect(screen.getByRole("status")).toBeVisible();
  act(() => vi.advanceTimersByTime(1));
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
});
