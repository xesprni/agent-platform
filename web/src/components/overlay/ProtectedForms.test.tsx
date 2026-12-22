/** 抽屉与短表单共用关闭契约，取消保稿、pending禁退、上下文切换作废旧确认。 */
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Drawer } from "./Drawer";
import { FormDialog } from "./FormDialog";

afterEach(cleanup);

it.each(["drawer", "dialog"])(
  "%s 的本地关闭确认取消保留输入、放弃只关闭一次",
  async (kind) => {
    const user = userEvent.setup();
    const close = vi.fn();
    function Example() {
      const [open, setOpen] = useState(true);
      const [value, setValue] = useState("");
      const Surface = kind === "drawer" ? Drawer : FormDialog;
      return (
        <Surface
          open={open}
          title="编辑配置"
          description="对象 a 的修订 2"
          dirty={value !== ""}
          footer={<button>保存</button>}
          onClose={() => {
            close();
            setOpen(false);
          }}
        >
          <input
            aria-label="配置名称"
            value={value}
            onChange={(event) => setValue(event.target.value)}
          />
        </Surface>
      );
    }
    render(<Example />);
    expect(screen.getByRole("dialog")).toHaveAccessibleDescription(
      "对象 a 的修订 2",
    );
    await user.type(screen.getByLabelText("配置名称"), "尚未提交");
    await user.click(screen.getByRole("button", { name: "取消" }));
    await user.click(screen.getByRole("button", { name: "继续编辑" }));
    expect(close).not.toHaveBeenCalled();
    expect(screen.getByLabelText("配置名称")).toHaveValue("尚未提交");
    expect(screen.getByRole("button", { name: "取消" })).toHaveFocus();
    await user.keyboard("{Escape}");
    await user.dblClick(screen.getByRole("button", { name: "放弃修改并关闭" }));
    expect(close).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  },
);

it.each(["drawer", "dialog"])(
  "%s pending阻止按钮、Escape和遮罩退出，并作废未完成的放弃确认",
  async (kind) => {
    const user = userEvent.setup();
    const close = vi.fn();
    const Surface = kind === "drawer" ? Drawer : FormDialog;
    function Example({ pending }: { pending: boolean }) {
      return (
        <Surface
          open
          title="提交配置"
          pending={pending}
          dirty
          footer={<button disabled={pending}>保存</button>}
          onClose={close}
        >
          <input aria-label="待提交文本" defaultValue="保留输入" />
        </Surface>
      );
    }
    const view = render(<Example pending={false} />);
    await user.keyboard("{Escape}");
    expect(screen.getByRole("alertdialog")).toBeVisible();
    view.rerender(<Example pending />);
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "取消" })).toBeDisabled();
    await user.keyboard("{Escape}");
    const backdrop = screen.getByRole("dialog").parentElement;
    if (!backdrop) throw new Error("缺少遮罩");
    fireEvent.click(backdrop);
    expect(close).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog")).toBeVisible();
    expect(screen.getByLabelText("待提交文本")).toHaveValue("保留输入");
    view.rerender(<Example pending={false} />);
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(screen.getByRole("alertdialog")).toBeVisible();
  },
);

it.each(["drawer", "dialog"])(
  "%s context变化清除旧关闭确认且不会调用新对象onClose",
  async (kind) => {
    const user = userEvent.setup();
    const oldClose = vi.fn();
    const newClose = vi.fn();
    const Surface = kind === "drawer" ? Drawer : FormDialog;
    const view = render(
      <Surface open title="对象a" contextKey="a:r1" dirty onClose={oldClose}>
        <input aria-label="名称" defaultValue="a" />
      </Surface>,
    );
    await user.keyboard("{Escape}");
    expect(screen.getByRole("alertdialog")).toBeVisible();
    view.rerender(
      <Surface open title="对象b" contextKey="b:r3" dirty onClose={newClose}>
        <input aria-label="名称" defaultValue="b" />
      </Surface>,
    );
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: "对象b" })).toBeVisible();
    expect(screen.getByLabelText("名称")).toHaveValue("b");
    expect(oldClose).not.toHaveBeenCalled();
    expect(newClose).not.toHaveBeenCalled();
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: "放弃修改并关闭" }));
    expect(newClose).toHaveBeenCalledTimes(1);
    expect(oldClose).not.toHaveBeenCalled();
  },
);
