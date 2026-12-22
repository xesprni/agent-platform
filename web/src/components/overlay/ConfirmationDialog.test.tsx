/** 验证可观察的确认契约：零请求取消、异步防重、错误保留及版本失效。 */
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ConfirmationDialog } from "./ConfirmationDialog";
import { Drawer } from "./Drawer";
afterEach(cleanup);
function Harness({
  onConfirm,
  contextKey = "policy:1:r2",
}: {
  onConfirm: () => Promise<void>;
  contextKey?: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button onClick={() => setOpen(true)}>发布候选</button>
      <button>背景操作</button>
      <ConfirmationDialog
        open={open}
        contextKey={contextKey}
        title="发布策略"
        description="发布所选候选，替换当前生效版本。"
        confirmLabel="确认发布"
        onConfirm={onConfirm}
        onClose={() => setOpen(false)}
      >
        <span>候选修订 2</span>
      </ConfirmationDialog>
    </>
  );
}
function deferred() {
  let resolve: () => void = () => undefined;
  let reject: (error: Error) => void = () => undefined;
  const promise = new Promise<void>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}
describe("站内确认", () => {
  it("初始焦点在取消，循环键盘焦点，取消不请求并恢复触发器", async () => {
    const user = userEvent.setup();
    const submit = vi.fn(async () => undefined);
    render(<Harness onConfirm={submit} />);
    const trigger = screen.getByRole("button", { name: "发布候选" });
    await user.click(trigger);
    expect(screen.getByRole("alertdialog", { name: "发布策略" })).toBeVisible();
    expect(screen.getByRole("button", { name: "取消" })).toHaveFocus();
    await user.tab({ shift: true });
    expect(screen.getByRole("button", { name: "确认发布" })).toHaveFocus();
    await user.tab();
    expect(screen.getByRole("button", { name: "取消" })).toHaveFocus();
    await user.click(screen.getByRole("button", { name: "取消" }));
    expect(submit).not.toHaveBeenCalled();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });
  it("Escape 与遮罩取消均不调用请求", async () => {
    const user = userEvent.setup();
    const submit = vi.fn(async () => undefined);
    render(<Harness onConfirm={submit} />);
    await user.click(screen.getByRole("button", { name: "发布候选" }));
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "发布候选" }));
    const backdrop = screen.getByRole("alertdialog").parentElement;
    if (!backdrop) throw new Error("缺少遮罩");
    fireEvent.click(backdrop);
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(submit).not.toHaveBeenCalled();
  });
  it("pending仅发一次请求，禁止退出，成功后关闭", async () => {
    const user = userEvent.setup();
    const request = deferred();
    const submit = vi.fn(() => request.promise);
    render(<Harness onConfirm={submit} />);
    await user.click(screen.getByRole("button", { name: "发布候选" }));
    const confirm = screen.getByRole("button", { name: "确认发布" });
    fireEvent.click(confirm);
    fireEvent.click(confirm);
    expect(submit).toHaveBeenCalledTimes(1);
    expect(confirm).toBeDisabled();
    expect(screen.getByRole("button", { name: "取消" })).toBeDisabled();
    await user.keyboard("{Escape}");
    expect(screen.getByRole("alertdialog")).toBeVisible();
    await act(async () => request.resolve());
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });
  it("服务端失败保留上下文和错误，允许显式重试", async () => {
    const user = userEvent.setup();
    const submit = vi
      .fn()
      .mockRejectedValueOnce(new Error("修订已变化，请重新读取。"))
      .mockResolvedValueOnce(undefined);
    render(<Harness onConfirm={submit} />);
    await user.click(screen.getByRole("button", { name: "发布候选" }));
    await user.click(screen.getByRole("button", { name: "确认发布" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("修订已变化");
    expect(screen.getByText("候选修订 2")).toBeVisible();
    expect(screen.getByRole("button", { name: "确认发布" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "确认发布" }));
    await waitFor(() =>
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
    );
    expect(submit).toHaveBeenCalledTimes(2);
  });
  it("对象或修订变化立即作废旧确认，不执行旧操作", async () => {
    const user = userEvent.setup();
    const submit = vi.fn(async () => undefined);
    const view = render(<Harness onConfirm={submit} />);
    await user.click(screen.getByRole("button", { name: "发布候选" }));
    view.rerender(<Harness onConfirm={submit} contextKey="policy:1:r3" />);
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(submit).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "发布候选" }));
    expect(screen.getByRole("alertdialog")).toBeVisible();
  });
  it("卸载旧请求后，迟到成功不关闭新打开的确认", async () => {
    const user = userEvent.setup();
    const request = deferred();
    const submit = vi.fn(() => request.promise);
    const view = render(<Harness onConfirm={submit} />);
    await user.click(screen.getByRole("button", { name: "发布候选" }));
    await user.click(screen.getByRole("button", { name: "确认发布" }));
    view.rerender(<Harness onConfirm={submit} contextKey="policy:2:r1" />);
    await user.click(screen.getByRole("button", { name: "发布候选" }));
    await act(async () => request.resolve());
    expect(screen.getByRole("alertdialog")).toBeVisible();
    expect(screen.getByRole("button", { name: "确认发布" })).toBeEnabled();
  });
});
it("抽屉关闭后恢复焦点并移除背景隔离", async () => {
  const user = userEvent.setup();
  function Example() {
    const [open, setOpen] = useState(false);
    return (
      <>
        <button onClick={() => setOpen(true)}>导航</button>
        <Drawer open={open} title="导航菜单" onClose={() => setOpen(false)}>
          <a href="#policies">策略</a>
        </Drawer>
      </>
    );
  }
  const view = render(<Example />);
  const trigger = screen.getByRole("button", { name: "导航" });
  await user.click(trigger);
  expect(screen.getByRole("dialog", { name: "导航菜单" })).toBeVisible();
  expect(view.container).toHaveAttribute("inert");
  await user.click(screen.getByRole("button", { name: "关闭侧栏" }));
  expect(trigger).toHaveFocus();
  expect(view.container).not.toHaveAttribute("inert");
});
