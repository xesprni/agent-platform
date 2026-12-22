/** 独立检查共享基础的组合边界，使用真实菜单、浮层与路由行为。 */
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, Link, RouterProvider } from "react-router-dom";
import { ModalSurface } from "./overlay/ModalSurface";
import { ActionMenu } from "./ActionMenu";
import { ConfirmationDialog } from "./overlay/ConfirmationDialog";
import { FormDialog } from "./overlay/FormDialog";
import { UnsavedChangesGuard } from "./overlay/UnsavedChangesGuard";
import { JsonEditor } from "./json";
import { TaskPage } from "./TaskPage";

afterEach(cleanup);

function MenuDialog({ last = false }: { last?: boolean }) {
  const [open, setOpen] = useState(true);
  return open ? (
    <ModalSurface
      labelledBy="task-title"
      dismissible
      onClose={() => setOpen(false)}
    >
      <h2 id="task-title">任务</h2>
      <button>前一操作</button>
      <ActionMenu
        items={[{ id: "inspect", label: "查看参数", onSelect: vi.fn() }]}
      />
      {!last && <button>后一操作</button>}
    </ModalSurface>
  ) : null;
}

it.each([false, true])(
  "菜单Tab返回触发位置后继续浮层顺序，末项=%s时仍不离开浮层",
  async (last) => {
    const user = userEvent.setup();
    render(<MenuDialog last={last} />);
    await user.click(screen.getByRole("button", { name: "更多操作" }));
    await user.tab();
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: last ? "前一操作" : "后一操作" }),
    ).toHaveFocus();
    await user.click(screen.getByRole("button", { name: "更多操作" }));
    await user.tab({ shift: true });
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "前一操作" })).toHaveFocus();
  },
);

it("浮层不把隐藏容器内的按钮作为初始或循环焦点", async () => {
  const user = userEvent.setup();
  render(
    <ModalSurface labelledBy="visible-title" dismissible onClose={vi.fn()}>
      <h2 id="visible-title">可见任务</h2>
      <section style={{ display: "none" }}>
        <button>隐藏起点</button>
      </section>
      <button>可见起点</button>
      <button>可见终点</button>
      <section style={{ display: "none" }}>
        <button>隐藏终点</button>
      </section>
    </ModalSurface>,
  );
  expect(screen.getByRole("button", { name: "可见起点" })).toHaveFocus();
  await user.tab({ shift: true });
  expect(screen.getByRole("button", { name: "可见终点" })).toHaveFocus();
  await user.tab();
  expect(screen.getByRole("button", { name: "可见起点" })).toHaveFocus();
});

it("菜单打开确认后关闭确认应恢复更多触发器，而非已卸载菜单", async () => {
  const user = userEvent.setup();
  function Example() {
    const [confirming, setConfirming] = useState(false);
    return (
      <ModalSurface labelledBy="menu-task" dismissible onClose={vi.fn()}>
        <h2 id="menu-task">对象操作</h2>
        <button>其它操作</button>
        <ActionMenu
          items={[
            {
              id: "publish",
              label: "发布对象",
              onSelect: () => setConfirming(true),
            },
          ]}
        />
        <ConfirmationDialog
          open={confirming}
          contextKey="object:a:r1"
          title="确认发布"
          confirmLabel="发布"
          onClose={() => setConfirming(false)}
          onConfirm={async () => undefined}
        />
      </ModalSurface>
    );
  }
  render(<Example />);
  await user.click(screen.getByRole("button", { name: "更多操作" }));
  await user.click(screen.getByRole("menuitem", { name: "发布对象" }));
  expect(screen.getByRole("alertdialog", { name: "确认发布" })).toBeVisible();
  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "取消" }));
  expect(screen.getByRole("button", { name: "更多操作" })).toHaveFocus();
});

it("原始JSON同时组合本地关闭与目录返回保护，路由只注册一个blocker", async () => {
  const user = userEvent.setup();
  function Editor() {
    const [open, setOpen] = useState(true);
    const [rawDirty, setRawDirty] = useState(false);
    return (
      <TaskPage title="编辑任务" backTo="/list?page=3&status=active">
        <UnsavedChangesGuard
          dirty={rawDirty}
          resourceKey="object:a:r1"
          resourceName="对象a"
        />
        <FormDialog
          open={open}
          title="局部参数"
          dirty={rawDirty}
          contextKey="object:a:r1"
          onClose={() => setOpen(false)}
          footer={<button>保存参数</button>}
        >
          <JsonEditor
            label="原始参数"
            value={{}}
            onApply={vi.fn()}
            onDirtyChange={setRawDirty}
          />
          <Link to="/list?page=3&status=active">返回来源</Link>
        </FormDialog>
      </TaskPage>
    );
  }
  const router = createMemoryRouter(
    [
      { path: "/editor", element: <Editor /> },
      { path: "/list", element: <h1>对象目录</h1> },
    ],
    { initialEntries: ["/editor"] },
  );
  render(<RouterProvider router={router} />);
  fireEvent.change(screen.getByLabelText("原始参数"), {
    target: { value: "{" },
  });
  await user.click(screen.getByRole("link", { name: "返回来源" }));
  expect(router.state.blockers.size).toBe(1);
  expect(screen.getByRole("alertdialog")).toHaveTextContent(
    "离开前放弃未保存的修改",
  );
  await user.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(router.state.location.pathname).toBe("/editor");
  expect(screen.getByLabelText("原始参数")).toHaveValue("{");
  await user.click(screen.getByRole("button", { name: "取消" }));
  expect(screen.getByRole("alertdialog")).toHaveTextContent("放弃未保存的修改");
  await user.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(screen.getByLabelText("原始参数")).toHaveValue("{");
  await user.click(screen.getByRole("link", { name: "返回来源" }));
  await user.click(screen.getByRole("button", { name: "放弃修改并离开" }));
  expect(screen.getByRole("heading", { name: "对象目录" })).toBeVisible();
  expect(router.state.location.search).toBe("?page=3&status=active");
  expect(document.body.style.overflow).toBe("");
});
