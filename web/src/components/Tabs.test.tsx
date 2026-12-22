/** 页签选择和容器缩窄时仅滚动本地容器；不抢焦点、不覆盖手动浏览位置。 */
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import userEvent from "@testing-library/user-event";
import { Tabs } from "./data";
const items = [
  { value: "first", label: "基本" },
  { value: "last", label: "记忆" },
];
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("选中页签越界才水平滚入，容器变化不抢焦点，普通重渲染不夺回手动滚动", () => {
  let resized: () => void = () => undefined;
  const disconnect = vi.fn();
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(callback: () => void) {
        resized = callback;
      }
      observe() {
        /* 测试主动触发容器尺寸变化。 */
      }
      disconnect = disconnect;
    },
  );
  let right = 300;
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(
    function (this: HTMLElement) {
      return this.getAttribute("role") === "tablist"
        ? new DOMRect(0, 0, 200, 40)
        : this.textContent === "记忆"
          ? new DOMRect(right - 80, 0, 80, 40)
          : new DOMRect(0, 0, 80, 40);
    },
  );
  const changed = vi.fn();
  const view = render(<Tabs items={items} value="last" onChange={changed} />);
  const list = screen.getByRole("tablist");
  expect(list.scrollLeft).toBe(100);
  list.scrollLeft = 40;
  view.rerender(<Tabs items={items} value="last" onChange={changed} />);
  expect(list.scrollLeft).toBe(40);
  screen.getByRole("tab", { name: "基本" }).focus();
  right = 240;
  act(resized);
  expect(list.scrollLeft).toBe(80);
  expect(screen.getByRole("tab", { name: "基本" })).toHaveFocus();
  right = 180;
  act(resized);
  expect(list.scrollLeft).toBe(80);
  view.rerender(<Tabs items={items} value="first" onChange={changed} />);
  expect(disconnect).toHaveBeenCalledTimes(1);
  view.unmount();
  expect(disconnect).toHaveBeenCalledTimes(2);
});

it("保持方向键手动激活契约，End只移动焦点不切换内容", () => {
  const changed = vi.fn();
  render(<Tabs items={items} value="first" onChange={changed} />);
  const first = screen.getByRole("tab", { name: "基本" });
  first.focus();
  fireEvent.keyDown(first, { key: "End" });
  expect(screen.getByRole("tab", { name: "记忆" })).toHaveFocus();
  expect(first).toHaveAttribute("aria-selected", "true");
  expect(changed).not.toHaveBeenCalled();
});

it.each(["click", "Enter", " "])(
  "%s 激活在受控值尚未更新时也只通知一次",
  async (action) => {
    const changed = vi.fn();
    const user = userEvent.setup();
    render(<Tabs items={items} value="first" onChange={changed} />);
    const last = screen.getByRole("tab", { name: "记忆" });
    if (action === "click") await user.click(last);
    else {
      last.focus();
      await user.keyboard(action === "Enter" ? "{Enter}" : " ");
    }
    expect(changed).toHaveBeenCalledExactlyOnceWith("last");
  },
);
