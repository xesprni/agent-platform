/** 验证浮层栈的可观察行为：顶层键盘、嵌层恢复和背景资源释放。 */
import { StrictMode, useEffect, useState } from "react";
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
import userEvent from "@testing-library/user-event";
import { ActionMenu } from "../ActionMenu";
import { Drawer } from "./Drawer";
import { FormDialog } from "./FormDialog";
import { OverlayPresence } from "./OverlayPresence";
import { ConfirmationDialog } from "./ConfirmationDialog";

afterEach(cleanup);

it("keepMounted关闭不锁背景或捕获焦点，重新打开保留同一内容实例", async () => {
  const user = userEvent.setup();
  const mounted = vi.fn();
  function Filters() {
    const [value, setValue] = useState("");
    useEffect(() => {
      mounted();
    }, []);
    return (
      <input
        aria-label="本地筛选"
        value={value}
        onChange={(event) => setValue(event.target.value)}
      />
    );
  }
  function Example() {
    const [open, setOpen] = useState(false);
    return (
      <>
        <button onClick={() => setOpen(true)}>会话设置入口</button>
        <button>背景下一项</button>
        <Drawer
          open={open}
          keepMounted
          title="常驻设置"
          onClose={() => setOpen(false)}
        >
          <Filters />
        </Drawer>
      </>
    );
  }
  const view = render(<Example />);
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(document.body.style.overflow).toBe("");
  expect(view.container).not.toHaveAttribute("inert");
  await user.click(screen.getByRole("button", { name: "会话设置入口" }));
  const input = screen.getByRole("textbox", { name: "本地筛选" });
  await user.type(input, "保留筛选");
  await user.click(screen.getByRole("button", { name: "关闭侧栏" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(input).not.toBeVisible();
  expect(document.body.style.overflow).toBe("");
  expect(view.container).not.toHaveAttribute("inert");
  await user.tab();
  expect(screen.getByRole("button", { name: "背景下一项" })).toHaveFocus();
  await user.click(screen.getByRole("button", { name: "会话设置入口" }));
  expect(screen.getByRole("textbox", { name: "本地筛选" })).toBe(input);
  expect(input).toHaveValue("保留筛选");
  expect(mounted).toHaveBeenCalledOnce();
});

it("keepMounted父层停用同步注销嵌套模态，重开保留子表单与原关闭保护", async () => {
  const user = userEvent.setup();
  function Child() {
    const [open, setOpen] = useState(false);
    const [value, setValue] = useState("");
    return (
      <>
        <button onClick={() => setOpen(true)}>编辑会话设置</button>
        <FormDialog
          open={open}
          title="子设置"
          dirty={!!value}
          onClose={() => {
            setValue("");
            setOpen(false);
          }}
        >
          <input
            aria-label="设置原因"
            value={value}
            onChange={(event) => setValue(event.target.value)}
          />
        </FormDialog>
      </>
    );
  }
  function Example({ open }: { open: boolean }) {
    return (
      <>
        <button>页面入口</button>
        <Drawer
          open={open}
          keepMounted
          title="父设置"
          onClose={() => undefined}
        >
          <Child />
        </Drawer>
      </>
    );
  }
  const view = render(<Example open />);
  await user.click(screen.getByRole("button", { name: "编辑会话设置" }));
  const input = screen.getByRole("textbox", { name: "设置原因" });
  await user.type(input, "必须保留");
  await user.keyboard("{Escape}");
  expect(screen.getByRole("alertdialog")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(input).toHaveValue("必须保留");
  view.rerender(<Example open={false} />);
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  expect(input).not.toBeVisible();
  expect(view.container).not.toHaveAttribute("inert");
  expect(document.body.style.overflow).toBe("");
  view.rerender(<Example open />);
  expect(screen.getByRole("dialog", { name: "子设置" })).toBeVisible();
  expect(screen.getByRole("textbox", { name: "设置原因" })).toBe(input);
  expect(input).toHaveValue("必须保留");
  await user.keyboard("{Escape}");
  await user.click(screen.getByRole("button", { name: "放弃修改并关闭" }));
  expect(
    screen.queryByRole("dialog", { name: "子设置" }),
  ).not.toBeInTheDocument();
  expect(screen.getByRole("dialog", { name: "父设置" })).toBeVisible();
});

function NestedForms() {
  const [form, setForm] = useState(false);
  const [drawer, setDrawer] = useState(false);
  const [name, setName] = useState("");
  return (
    <>
      <button onClick={() => setForm(true)}>创建对象</button>
      <button>背景动作</button>
      <FormDialog open={form} title="对象表单" onClose={() => setForm(false)}>
        <button onClick={() => setDrawer(true)}>配置参数</button>
        <Drawer
          open={drawer}
          title="参数配置"
          size="medium"
          dirty={name !== ""}
          contextKey="object:a"
          onClose={() => setDrawer(false)}
          footer={<button>保存参数</button>}
        >
          <input
            aria-label="参数名称"
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
          <button hidden>隐藏动作</button>
        </Drawer>
      </FormDialog>
    </>
  );
}

it("FormDialog→Drawer→关闭确认只由顶层处理Tab/Escape，并逐层恢复焦点", async () => {
  const user = userEvent.setup();
  const view = render(
    <StrictMode>
      <NestedForms />
    </StrictMode>,
  );
  const trigger = screen.getByRole("button", { name: "创建对象" });
  await user.click(trigger);
  const drawerTrigger = screen.getByRole("button", { name: "配置参数" });
  const form = screen.getByRole("dialog", { name: "对象表单" });
  await user.click(drawerTrigger);
  const drawer = screen.getByRole("dialog", { name: "参数配置" });
  expect(form.closest(".overlay-portal")).toHaveAttribute("inert");
  await user.type(screen.getByLabelText("参数名称"), "本地草稿");
  const close = screen.getByRole("button", { name: "取消" });
  await user.click(close);
  const confirmation = screen.getByRole("alertdialog");
  expect(drawer.closest(".overlay-portal")).toHaveAttribute("inert");
  expect(
    within(confirmation).getByRole("button", { name: "继续编辑" }),
  ).toHaveFocus();
  await user.tab({ shift: true });
  expect(
    within(confirmation).getByRole("button", { name: "放弃修改并关闭" }),
  ).toHaveFocus();
  await user.tab();
  expect(
    within(confirmation).getByRole("button", { name: "继续编辑" }),
  ).toHaveFocus();
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  expect(drawer).toBeVisible();
  expect(close).toHaveFocus();
  expect(screen.getByLabelText("参数名称")).toHaveValue("本地草稿");
  expect(document.body.style.overflow).toBe("hidden");
  expect(view.container).toHaveAttribute("inert");
  await user.keyboard("{Escape}");
  await user.click(screen.getByRole("button", { name: "放弃修改并关闭" }));
  expect(
    screen.queryByRole("dialog", { name: "参数配置" }),
  ).not.toBeInTheDocument();
  expect(drawerTrigger).toHaveFocus();
  expect(form.closest(".overlay-portal")).not.toHaveAttribute("inert");
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(trigger).toHaveFocus();
  expect(view.container).not.toHaveAttribute("inert");
  expect(document.body.style.overflow).toBe("");
});

it("同次挂载的父子浮层保持子层在上方，背景聚焦无法逃出", async () => {
  const user = userEvent.setup();
  render(
    <FormDialog open title="外层" onClose={vi.fn()}>
      <button>父层操作</button>
      <Drawer open title="内层" onClose={vi.fn()}>
        <button data-dialog-initial>内层起点</button>
        <button style={{ display: "none" }}>不可见</button>
        <button>内层终点</button>
      </Drawer>
    </FormDialog>,
  );
  expect(screen.getByRole("button", { name: "内层起点" })).toHaveFocus();
  const parentButton = screen.getByRole("button", {
    name: "父层操作",
    hidden: true,
  });
  act(() => parentButton.focus());
  expect(screen.getByRole("button", { name: "内层起点" })).toHaveFocus();
  await user.tab();
  expect(screen.getByRole("button", { name: "内层终点" })).toHaveFocus();
  await user.tab();
  expect(screen.getByRole("button", { name: "关闭侧栏" })).toHaveFocus();
});

it("下层先卸载仍保留顶层焦点和滚动锁，末层卸载恢复既有背景属性", async () => {
  const user = userEvent.setup();
  const background = document.createElement("aside");
  background.setAttribute("aria-hidden", "false");
  background.setAttribute("inert", "");
  document.body.appendChild(background);
  document.body.style.overflow = "clip";
  function Example({ lower, upper }: { lower: boolean; upper: boolean }) {
    return (
      <>
        <button>原页面入口</button>
        <Drawer open={lower} title="下层" onClose={vi.fn()}>
          <button>下层按钮</button>
        </Drawer>
        <FormDialog open={upper} title="上层" onClose={vi.fn()}>
          <button>上层按钮</button>
        </FormDialog>
      </>
    );
  }
  const view = render(<Example lower={false} upper={false} />);
  const trigger = screen.getByRole("button", { name: "原页面入口" });
  await user.click(trigger);
  view.rerender(<Example lower upper={false} />);
  view.rerender(<Example lower upper />);
  const topButton = screen.getByRole("button", { name: "上层按钮" });
  await user.click(topButton);
  const lateBackground = document.createElement("section");
  document.body.appendChild(lateBackground);
  await waitFor(() => expect(lateBackground).toHaveAttribute("inert"));
  view.rerender(<Example lower={false} upper />);
  expect(topButton).toHaveFocus();
  expect(document.body.style.overflow).toBe("hidden");
  expect(view.container).toHaveAttribute("inert");
  view.rerender(<Example lower={false} upper={false} />);
  expect(trigger).toHaveFocus();
  expect(document.body.style.overflow).toBe("clip");
  expect(background).toHaveAttribute("inert");
  expect(background).toHaveAttribute("aria-hidden", "false");
  expect(lateBackground).not.toHaveAttribute("inert");
  expect(lateBackground).not.toHaveAttribute("aria-hidden");
  expect(view.container).not.toHaveAttribute("inert");
  background.remove();
  lateBackground.remove();
  document.body.style.overflow = "";
});

it("菜单Escape先关闭菜单，随后关闭Drawer，再处理父层确认", async () => {
  const user = userEvent.setup();
  function Example() {
    const [drawer, setDrawer] = useState(true);
    const [form, setForm] = useState(true);
    return (
      <FormDialog
        open={form}
        title="父任务"
        dirty
        onClose={() => setForm(false)}
      >
        <Drawer open={drawer} title="辅助参数" onClose={() => setDrawer(false)}>
          <ActionMenu
            items={[
              { id: "inspect", label: "查看参数", onSelect: () => undefined },
            ]}
          />
        </Drawer>
      </FormDialog>
    );
  }
  render(<Example />);
  await user.click(screen.getByRole("button", { name: "更多操作" }));
  expect(screen.getByRole("menuitem", { name: "查看参数" })).toHaveFocus();
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  expect(screen.getByRole("dialog", { name: "辅助参数" })).toBeVisible();
  await user.keyboard("{Escape}");
  expect(
    screen.queryByRole("dialog", { name: "辅助参数" }),
  ).not.toBeInTheDocument();
  expect(screen.getByRole("dialog", { name: "父任务" })).toBeVisible();
  await user.keyboard("{Escape}");
  expect(screen.getByRole("alertdialog")).toHaveTextContent("放弃未保存的修改");
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  expect(screen.getByRole("dialog", { name: "父任务" })).toBeVisible();
});

it("旧对象中pending确认的迟到结果不关闭新上下文，局部输入重建", async () => {
  let complete: () => void = () => undefined;
  const request = new Promise<void>((resolve) => {
    complete = resolve;
  });
  const close = vi.fn();
  const user = userEvent.setup();
  function Draft() {
    const [value, setValue] = useState("");
    return (
      <input
        aria-label="对象输入"
        value={value}
        onChange={(event) => setValue(event.target.value)}
      />
    );
  }
  function DrawerBody({ context }: { context: string }) {
    const [confirming, setConfirming] = useState(false);
    return (
      <>
        <Draft />
        <button onClick={() => setConfirming(true)}>提交确认</button>
        <ConfirmationDialog
          open={confirming}
          contextKey={context}
          title="执行对象操作"
          confirmLabel="执行"
          onConfirm={() => request}
          onClose={() => {
            setConfirming(false);
            close();
          }}
        />
      </>
    );
  }
  function Example({ context }: { context: string }) {
    return (
      <Drawer
        open
        title={`对象 ${context}`}
        contextKey={context}
        onClose={close}
        dirty
      >
        <DrawerBody context={context} />
      </Drawer>
    );
  }
  const view = render(<Example context="a" />);
  await user.type(screen.getByLabelText("对象输入"), "属于a");
  await user.click(screen.getByRole("button", { name: "提交确认" }));
  await user.click(screen.getByRole("button", { name: "执行" }));
  view.rerender(<Example context="b" />);
  expect(screen.getByRole("dialog", { name: "对象 b" })).toBeVisible();
  expect(screen.getByLabelText("对象输入")).toHaveValue("");
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  await act(async () => complete());
  expect(close).not.toHaveBeenCalled();
  expect(screen.getByRole("dialog", { name: "对象 b" })).toBeVisible();
  await user.keyboard("{Escape}");
  expect(screen.getByRole("alertdialog")).toHaveTextContent("放弃未保存的修改");
});

it("下层遮罩不会绕过顶层确认", async () => {
  const user = userEvent.setup();
  render(<NestedForms />);
  await user.click(screen.getByRole("button", { name: "创建对象" }));
  await user.click(screen.getByRole("button", { name: "配置参数" }));
  const drawer = screen.getByRole("dialog", { name: "参数配置" });
  await user.type(screen.getByLabelText("参数名称"), "保留");
  await user.keyboard("{Escape}");
  const backdrop = drawer.parentElement;
  if (!backdrop) throw new Error("缺少抽屉遮罩");
  fireEvent.click(backdrop);
  expect(screen.getByRole("alertdialog")).toBeVisible();
  await user.keyboard("{Escape}");
  expect(screen.getByLabelText("参数名称")).toHaveValue("保留");
});

it("条件挂载的抽屉退场时立即归还焦点，旧动画完成不能卸载重开的任务", async () => {
  const user = userEvent.setup();
  let finishExit = () => {};
  const finished = new Promise<void>((resolve) => {
    finishExit = resolve;
  });
  function Example() {
    const [open, setOpen] = useState(false);
    return (
      <>
        <button onClick={() => setOpen(true)}>打开任务</button>
        <OverlayPresence>
          {open && (
            <Drawer open title="临时任务" onClose={() => setOpen(false)}>
              <input aria-label="任务草稿" />
            </Drawer>
          )}
        </OverlayPresence>
      </>
    );
  }
  render(<Example />);
  const trigger = screen.getByRole("button", { name: "打开任务" });
  await user.click(trigger);
  const draft = screen.getByRole("textbox");
  await user.type(draft, "原任务");
  const backdrop = screen.getByRole("dialog").parentElement;
  if (!backdrop) throw new Error("缺少遮罩");
  Object.defineProperty(backdrop, "getAnimations", {
    value: () => [{ finished }],
  });
  await user.keyboard("{Escape}");
  expect(backdrop).toBeInTheDocument();
  expect(backdrop).toHaveAttribute("inert");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(trigger).toHaveFocus();
  expect(document.body.style.overflow).not.toBe("hidden");
  await user.click(trigger);
  const newDraft = screen.getByRole("textbox");
  expect(newDraft).not.toBe(draft);
  expect(newDraft).toHaveValue("");
  await act(async () => finishExit());
  expect(screen.getByRole("textbox")).toBe(newDraft);
  expect(document.body.style.overflow).toBe("hidden");
});
