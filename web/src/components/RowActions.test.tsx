/** 验证溢出收纳仍调用原确认流程，取消零写入，列宽恢复后动作可重新展开。 */
import { afterEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { RowActions } from "./RowActions";
import { Button } from "./Button";
import { ConfirmedStateButton } from "./ConfirmedStateButton";
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
it("窄列收进更多，选择停止仍二次确认且取消不写入，宽列恢复展开", async () => {
  let width = 260;
  let resize: (() => void) | undefined;
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(callback: () => void) {
        resize ??= callback;
      }
      observe() {}
      disconnect() {}
    },
  );
  const original = HTMLElement.prototype.getBoundingClientRect;
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(
    function (this: HTMLElement) {
      const bounds = original.call(this);
      return this.classList.contains("row-actions")
        ? { ...bounds, width }
        : bounds;
    },
  );
  const write = vi.fn().mockResolvedValue(undefined);
  render(
    <div className="data-table">
      <RowActions>
        <Button>编辑</Button>
        <Button>日志</Button>
        <ConfirmedStateButton
          name="演示目标"
          enabled
          contextKey="demo:1"
          disabled={false}
          pending={false}
          description="仅预览停止确认"
          onConfirm={write}
        />
        <Button disabled>删除</Button>
      </RowActions>
    </div>,
  );
  expect(screen.getByRole("button", { name: "停止 演示目标" })).toHaveAttribute(
    "data-row-action-overflow",
  );
  fireEvent.click(screen.getByRole("button", { name: "更多" }));
  const menu = await screen.findByRole("menu");
  expect(within(menu).getByRole("menuitem", { name: "删除" })).toBeDisabled();
  fireEvent.click(within(menu).getByRole("menuitem", { name: "停止" }));
  await screen.findByRole("alertdialog");
  expect(write).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  await waitFor(() =>
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
  );
  expect(write).not.toHaveBeenCalled();
  await act(async () => {
    width = 640;
    resize?.();
  });
  await waitFor(() =>
    expect(
      screen.queryByRole("button", { name: "更多" }),
    ).not.toBeInTheDocument(),
  );
  expect(
    screen.getByRole("button", { name: "停止 演示目标" }),
  ).not.toHaveAttribute("data-row-action-overflow");
});

it("多行共享观察器，同帧先读所有宽度且卸载行不再写入", async () => {
  const calls: string[] = [];
  const disconnect = vi.fn();
  let resize = () => {};
  const created = vi.fn();
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(callback: () => void) {
        resize = callback;
        created();
      }
      observe() {}
      disconnect() {
        disconnect();
      }
    },
  );
  const { container, unmount } = render(
    <div className="data-table">
      {["甲", "乙"].map((label) => (
        <RowActions key={label}>
          <Button>{label}</Button>
          <Button>日志</Button>
        </RowActions>
      ))}
    </div>,
  );
  expect(created).toHaveBeenCalledOnce();
  container.querySelectorAll(".row-actions").forEach((element) => {
    vi.spyOn(element, "getBoundingClientRect").mockImplementation(() => {
      calls.push("读");
      return new DOMRect(0, 0, 80, 40);
    });
  });
  container.querySelectorAll("button").forEach((button) => {
    vi.spyOn(button, "toggleAttribute").mockImplementation(() => {
      calls.push("写");
      return true;
    });
  });
  resize();
  resize();
  await waitFor(() => expect(calls.slice(0, 3)).toEqual(["读", "读", "写"]));
  resize();
  unmount();
  expect(disconnect).toHaveBeenCalledOnce();
});
