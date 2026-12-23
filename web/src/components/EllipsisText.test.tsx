import { Drawer } from "./overlay/Drawer";
import userEvent from "@testing-library/user-event";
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

it("未经悬停即可双向 Tab，跨过短文本及禁用控件，宽度改变后按当前截断情况重新导航", async () => {
  const user = userEvent.setup();
  render(
    <>
      <button>开始</button>
      <EllipsisText text="短文" />
      <button disabled>禁用</button>
      <EllipsisText text="第一段" />
      <EllipsisText text="第二段" />
      <button>结束</button>
      <EllipsisText text="下一行" />
    </>,
  );
  const first = screen.getByText("第一段");
  const second = screen.getByText("第二段");
  const longWidth = vi.fn(() => 150);
  const farWidth = vi.fn(() => 180);
  let available = 100;
  for (const text of [first, second]) {
    Object.defineProperties(text, {
      scrollWidth: { get: longWidth },
      clientWidth: { get: () => (text === first ? available : 100) },
    });
  }
  Object.defineProperty(screen.getByText("下一行"), "scrollWidth", {
    get: farWidth,
  });
  expect(longWidth).not.toHaveBeenCalled();
  await user.tab();
  expect(screen.getByText("开始")).toHaveFocus();
  expect(longWidth).not.toHaveBeenCalled();
  await user.tab();
  expect(first).toHaveFocus();
  expect(screen.getByText("短文")).not.toHaveAttribute("tabindex");
  await user.tab();
  expect(second).toHaveFocus();
  await user.tab();
  expect(screen.getByText("结束")).toHaveFocus();
  expect(farWidth).not.toHaveBeenCalled();
  available = 200;
  await user.tab({ shift: true });
  expect(second).toHaveFocus();
  await user.tab({ shift: true });
  expect(screen.getByText("开始")).toHaveFocus();
  expect(first).not.toHaveAttribute("tabindex");
  await user.tab();
  expect(second).toHaveFocus();
  available = 80;
  await user.tab({ shift: true });
  expect(first).toHaveFocus();
  expect(await screen.findByRole("tooltip")).toHaveTextContent("第一段");
  await user.tab({ shift: true });
  expect(screen.getByText("开始")).toHaveFocus();
  expect(screen.queryByRole("tooltip")).toBeNull();
});

it("首次反向进入可聚焦截断项，点击按实际宽度切换全文提示", async () => {
  const user = userEvent.setup();
  render(
    <>
      <EllipsisText text="前文" />
      <EllipsisText text="末项" />
      <button>结束</button>
    </>,
  );
  const text = screen.getByText("前文");
  const width = vi.fn(() => 150);
  Object.defineProperties(text, {
    scrollWidth: { get: width },
    clientWidth: { value: 100 },
  });
  screen.getByText("结束").focus();
  await user.tab({ shift: true });
  expect(text).toHaveFocus();
  fireEvent.blur(text);
  fireEvent.click(text);
  expect(screen.getByRole("tooltip")).toHaveTextContent("前文");
  fireEvent.click(text);
  expect(screen.queryByRole("tooltip")).toBeNull();
  width.mockReturnValue(100);
  fireEvent.click(text);
  expect(screen.queryByRole("tooltip")).toBeNull();
});

it("上次 Tab 被取消后重新测量，已展开的候选不残留停靠点", async () => {
  const user = userEvent.setup();
  render(
    <>
      <button>前项</button>
      <EllipsisText text="会变宽的说明" />
      <button>后项</button>
    </>,
  );
  const text = screen.getByText("会变宽的说明");
  const width = vi.fn(() => 150);
  Object.defineProperties(text, {
    scrollWidth: { get: width },
    clientWidth: { value: 100 },
  });
  const start = screen.getByText("前项");
  start.focus();
  start.addEventListener("keydown", (event) => event.preventDefault(), {
    once: true,
  });
  await user.tab();
  expect(start).toHaveFocus();
  width.mockReturnValue(100);
  await user.tab();
  expect(screen.getByText("后项")).toHaveFocus();
  expect(text).not.toHaveAttribute("tabindex");
});

it("模态首尾循环只包含真实截断项，保留已有焦点边界", async () => {
  const user = userEvent.setup();
  render(
    <Drawer open title="说明" onClose={vi.fn()}>
      <EllipsisText text="长说明" />
      <EllipsisText text="末端短文" />
    </Drawer>,
  );
  const close = screen.getByRole("button", { name: "关闭侧栏" });
  const text = screen.getByText("长说明");
  Object.defineProperties(text, {
    scrollWidth: { value: 140 },
    clientWidth: { value: 100 },
  });
  close.focus();
  await user.tab({ shift: true });
  expect(text).toHaveFocus();
  await user.tab();
  expect(close).toHaveFocus();
  expect(screen.getByText("末端短文")).not.toHaveAttribute("tabindex");
});
