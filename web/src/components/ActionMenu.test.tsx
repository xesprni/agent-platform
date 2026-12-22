/** 低频菜单的键盘、焦点与异步失败均从用户可观察行为验证。 */
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { useState } from "react";
import { ActionMenu, type ActionMenuItem } from "./ActionMenu";
import { ConfirmationDialog } from "./overlay/ConfirmationDialog";
import { OverlayActivityScope } from "./overlay/ModalSurface";

afterEach(cleanup);

it("一级动作直接可达并复用异步防重和错误反馈", async () => {
  let reject: ((reason: Error) => void) | undefined;
  const remove = vi.fn(
    () =>
      new Promise<void>((_, fail) => {
        reject = fail;
      }),
  );
  render(
    <ActionMenu
      presentation="inline"
      contextLabel="固定资源"
      items={[{ id: "delete", label: "删除", danger: true, onSelect: remove }]}
    />,
  );
  expect(
    screen.queryByRole("button", { name: "更多操作" }),
  ).not.toBeInTheDocument();
  const button = screen.getByRole("button", { name: "删除" });
  fireEvent.click(button);
  fireEvent.click(button);
  expect(remove).toHaveBeenCalledOnce();
  expect(button).toBeDisabled();
  await act(async () => reject?.(new Error("修订冲突")));
  expect(screen.getByRole("alert")).toHaveTextContent("修订冲突");
  expect(button).toBeEnabled();
});

it("工作视图停用撤销菜单周期，旧异步失败不能污染重开菜单或抢焦点", async () => {
  let reject: ((failure: Error) => void) | undefined;
  const action = vi.fn(
    () =>
      new Promise<void>((_, fail) => {
        reject = fail;
      }),
  );
  const content = (active: boolean) => (
    <OverlayActivityScope active={active}>
      <ActionMenu
        items={[{ id: "save", label: "保存配置", onSelect: action }]}
      />
    </OverlayActivityScope>
  );
  const view = render(content(true));
  const trigger = screen.getByRole("button", { name: "更多操作" });
  fireEvent.click(trigger);
  fireEvent.click(screen.getByRole("menuitem", { name: "保存配置" }));
  view.rerender(content(false));
  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  const focus = vi.spyOn(trigger, "focus");
  fireEvent.keyDown(trigger, { key: "ArrowDown" });
  fireEvent.click(trigger);
  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  expect(focus).not.toHaveBeenCalled();
  view.rerender(content(true));
  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  fireEvent.click(trigger);
  const menu = screen.getByRole("menu");
  expect(menu).toHaveFocus();
  focus.mockClear();
  await act(async () => reject?.(new Error("旧周期失败")));
  expect(menu).toBeVisible();
  expect(menu).toHaveFocus();
  expect(focus).not.toHaveBeenCalled();
  expect(screen.queryByText("旧周期失败")).not.toBeInTheDocument();
  expect(screen.getByRole("menuitem", { name: "保存配置" })).toBeEnabled();
  expect(action).toHaveBeenCalledOnce();
});

it("对象上下文保留完整名称，键盘只在可用动作间移动并可回焦", async () => {
  const contextLabel = "华东生产分析连接-风险核验明细与跨库访问账号";
  render(
    <ActionMenu
      contextLabel={contextLabel}
      items={[
        { id: "inspect", label: "查看配置", onSelect: vi.fn() },
        { id: "locked", label: "轮换凭据", disabled: true, onSelect: vi.fn() },
        { id: "remove", label: "软删除连接", danger: true, onSelect: vi.fn() },
      ]}
    />,
  );
  const user = userEvent.setup();
  const trigger = screen.getByRole("button", { name: "更多操作" });
  trigger.focus();
  await user.keyboard("{ArrowDown}");
  const menu = screen.getByRole("menu");
  expect(menu).toHaveAccessibleDescription(contextLabel);
  expect(screen.getByText(contextLabel)).toHaveTextContent(contextLabel);
  expect(screen.getAllByRole("menuitem")).toHaveLength(3);
  expect(screen.getByRole("menuitem", { name: "查看配置" })).toHaveFocus();
  await user.keyboard("{ArrowDown}");
  expect(screen.getByRole("menuitem", { name: "软删除连接" })).toHaveFocus();
  await user.keyboard("{Home}");
  expect(screen.getByRole("menuitem", { name: "查看配置" })).toHaveFocus();
  await user.keyboard("{End}{Escape}");
  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  expect(trigger).toHaveFocus();
});

function mount(
  items: readonly ActionMenuItem[] = [
    { id: "edit", label: "编辑配置", onSelect: vi.fn() },
    { id: "disabled", label: "无权发布", disabled: true, onSelect: vi.fn() },
    { id: "delete", label: "删除连接", danger: true, onSelect: vi.fn() },
  ],
) {
  const view = render(
    <>
      <ActionMenu items={items} />
      <button>后续操作</button>
    </>,
  );
  return {
    ...view,
    user: userEvent.setup(),
    trigger: screen.getByRole("button", { name: "更多操作" }),
  };
}

it("键盘打开、跳过禁用项、循环移动并用Escape恢复触发器", async () => {
  const { user, trigger } = mount();
  trigger.focus();
  await user.keyboard("{ArrowDown}");
  expect(trigger).toHaveAttribute("aria-expanded", "true");
  const menu = screen.getByRole("menu", { name: "更多操作" });
  expect(menu).toBeInTheDocument();
  const edit = screen.getByRole("menuitem", { name: "编辑配置" });
  const remove = screen.getByRole("menuitem", { name: "删除连接" });
  expect(edit).toHaveFocus();
  expect(screen.getByRole("menuitem", { name: "无权发布" })).toBeDisabled();
  expect(remove).toHaveClass("action-menu__item--danger");
  await user.keyboard("{ArrowDown}");
  expect(remove).toHaveFocus();
  await user.keyboard("{ArrowDown}");
  expect(edit).toHaveFocus();
  await user.keyboard("{End}");
  expect(remove).toHaveFocus();
  await user.keyboard("{Home}");
  expect(edit).toHaveFocus();
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  expect(trigger).toHaveFocus();
  await user.keyboard("{ArrowUp}");
  expect(screen.getByRole("menuitem", { name: "删除连接" })).toHaveFocus();
});

it("Enter和空格可打开/选择动作，disabled不执行，危险动作由业务回调决定", async () => {
  const denied = vi.fn();
  const remove = vi.fn();
  const { user, trigger } = mount([
    { id: "denied", label: "不可执行", disabled: true, onSelect: denied },
    { id: "remove", label: "停用连接", danger: true, onSelect: remove },
  ]);
  trigger.focus();
  await user.keyboard("{Enter}");
  fireEvent.click(screen.getByRole("menuitem", { name: "不可执行" }));
  expect(denied).not.toHaveBeenCalled();
  await user.keyboard(" ");
  expect(remove).toHaveBeenCalledTimes(1);
  await waitFor(() =>
    expect(screen.queryByRole("menu")).not.toBeInTheDocument(),
  );
  expect(trigger).toHaveFocus();
});

it("外点与Tab关闭，焦点可以继续后续操作", async () => {
  const { user, trigger } = mount();
  await user.click(trigger);
  await user.click(screen.getByRole("button", { name: "后续操作" }));
  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "后续操作" })).toHaveFocus();
  await user.click(trigger);
  await user.tab();
  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "后续操作" })).toHaveFocus();
});

it("异步动作同步防重，失败保持可见并可重试，成功后恢复焦点", async () => {
  let reject: ((failure: Error) => void) | undefined;
  const action = vi.fn(
    () =>
      new Promise<void>((_, rejectPromise) => {
        reject = rejectPromise;
      }),
  );
  const { user, trigger } = mount([
    { id: "save", label: "保存配置", onSelect: action },
  ]);
  await user.click(trigger);
  const save = screen.getByRole("menuitem", { name: "保存配置" });
  fireEvent.click(save);
  fireEvent.click(save);
  expect(action).toHaveBeenCalledTimes(1);
  expect(save).toBeDisabled();
  expect(trigger).toHaveFocus();
  await act(async () => reject?.(new Error("修订冲突，请检查当前配置。")));
  expect(screen.getByRole("alert")).toHaveTextContent(
    "修订冲突，请检查当前配置。",
  );
  expect(save).toBeEnabled();
  expect(save).toHaveFocus();
  action.mockImplementationOnce(async () => {});
  await user.click(save);
  expect(action).toHaveBeenCalledTimes(2);
  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  expect(trigger).toHaveFocus();
});

it("关闭后旧异步完成不关闭重新打开的菜单，也不抢外部焦点", async () => {
  let finish: (() => void) | undefined;
  const action = vi.fn(
    () =>
      new Promise<void>((resolve) => {
        finish = resolve;
      }),
  );
  const { user, trigger } = mount([
    { id: "save", label: "保存配置", onSelect: action },
  ]);
  await user.click(trigger);
  await user.click(screen.getByRole("menuitem", { name: "保存配置" }));
  await user.keyboard("{Escape}");
  await user.click(trigger);
  await act(async () => finish?.());
  expect(screen.getByRole("menu")).toBeInTheDocument();
  expect(screen.getByRole("menuitem", { name: "保存配置" })).toBeEnabled();
  await user.click(screen.getByRole("button", { name: "后续操作" }));
  expect(screen.getByRole("button", { name: "后续操作" })).toHaveFocus();
});

it("全部禁用时菜单仍可Escape关闭，空菜单不提供可执行入口", async () => {
  const { user, trigger, rerender } = mount([
    { id: "locked", label: "权限不足", disabled: true, onSelect: vi.fn() },
  ]);
  await user.click(trigger);
  expect(screen.getByRole("menu")).toHaveFocus();
  await user.keyboard("{ArrowDown}{Escape}");
  expect(trigger).toHaveFocus();
  rerender(<ActionMenu items={[]} />);
  expect(screen.getByRole("button", { name: "更多操作" })).toBeDisabled();
});

it("菜单portal留在所属dialog内，避免脱离父弹层焦点边界", async () => {
  render(
    <div role="dialog" aria-label="编辑任务">
      <ActionMenu
        label="任务更多"
        items={[{ id: "edit", label: "编辑配置", onSelect: vi.fn() }]}
      />
    </div>,
  );
  await userEvent
    .setup()
    .click(screen.getByRole("button", { name: "任务更多" }));
  expect(screen.getByRole("dialog")).toContainElement(screen.getByRole("menu"));
});

it("同步菜单动作打开确认时，确认关闭恢复仍存在的菜单触发器", async () => {
  function Task() {
    const [confirmationOpen, setConfirmationOpen] = useState(false);
    return (
      <>
        <button>其它操作</button>
        <ActionMenu
          items={[
            {
              id: "publish",
              label: "发布配置",
              onSelect: () => setConfirmationOpen(true),
            },
          ]}
        />
        <ConfirmationDialog
          open={confirmationOpen}
          contextKey="profile-a:1"
          title="发布配置"
          description="发布当前修订。"
          confirmLabel="确认发布"
          onClose={() => setConfirmationOpen(false)}
          onConfirm={async () => {}}
        />
      </>
    );
  }
  const user = userEvent.setup();
  render(<Task />);
  const trigger = screen.getByRole("button", { name: "更多操作" });
  await user.click(trigger);
  await user.click(screen.getByRole("menuitem", { name: "发布配置" }));
  expect(screen.getByRole("alertdialog")).toBeInTheDocument();
  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "取消" }));
  expect(trigger).toHaveFocus();
});

it("默认使用紧凑图标入口，分组与危险动作分隔，禁用原因独立描述", async () => {
  render(
    <ActionMenu
      label="连接甲更多操作"
      items={[
        {
          id: "inspect",
          label: "查看配置",
          icon: <svg data-testid="inspect-icon" />,
          group: "read",
          onSelect: vi.fn(),
        },
        {
          id: "edit",
          label: "编辑配置",
          group: "manage",
          disabled: true,
          description: "缺少管理权限",
          onSelect: vi.fn(),
        },
        { id: "remove", label: "删除连接", danger: true, onSelect: vi.fn() },
      ]}
    />,
  );
  const trigger = screen.getByRole("button", { name: "连接甲更多操作" });
  expect(trigger).toHaveClass("ui-icon-button");
  expect(trigger).not.toHaveTextContent("连接甲更多操作");
  await userEvent.setup().click(trigger);
  expect(screen.getAllByRole("separator")).toHaveLength(2);
  expect(screen.getByTestId("inspect-icon").parentElement).toHaveAttribute(
    "aria-hidden",
    "true",
  );
  expect(
    screen.getByRole("menuitem", { name: "编辑配置" }),
  ).toHaveAccessibleDescription("缺少管理权限");
});

it("首列菜单不越入侧导航，靠右及底部入口在工作区与视口交集内翻转", async () => {
  render(
    <main aria-label="工作区">
      <ActionMenu
        items={[{ id: "inspect", label: "查看", onSelect: vi.fn() }]}
      />
    </main>,
  );
  const scope = screen.getByRole("main");
  const trigger = screen.getByRole("button", { name: "更多操作" });
  vi.spyOn(scope, "getBoundingClientRect").mockReturnValue(
    new DOMRect(216, 52, 1000, 716),
  );
  const triggerBounds = vi
    .spyOn(trigger, "getBoundingClientRect")
    .mockReturnValue(new DOMRect(232, 180, 32, 32));
  await userEvent.setup().click(trigger);
  const menu = screen.getByRole("menu");
  expect(Number.parseFloat(menu.style.left)).toBe(224);
  vi.spyOn(menu, "getBoundingClientRect").mockReturnValue(
    new DOMRect(0, 0, 196, 200),
  );
  triggerBounds.mockReturnValue(
    new DOMRect(window.innerWidth - 40, window.innerHeight - 48, 32, 32),
  );
  fireEvent(window, new Event("resize"));
  expect(
    Number.parseFloat(menu.style.left) + Number.parseFloat(menu.style.width),
  ).toBeLessThanOrEqual(window.innerWidth - 8);
  expect(Number.parseFloat(menu.style.top)).toBe(
    window.innerHeight - 48 - 200 - 4,
  );
});

it("活动对话框边界优先于背后工作区，过窄时菜单缩入可见交集", async () => {
  render(
    <main>
      <div role="dialog" aria-label="轮换凭据">
        <ActionMenu
          items={[{ id: "inspect", label: "查看", onSelect: vi.fn() }]}
        />
      </div>
    </main>,
  );
  vi.spyOn(screen.getByRole("dialog"), "getBoundingClientRect").mockReturnValue(
    new DOMRect(window.innerWidth - 140, 100, 300, 400),
  );
  const trigger = screen.getByRole("button");
  vi.spyOn(trigger, "getBoundingClientRect").mockReturnValue(
    new DOMRect(window.innerWidth - 120, 160, 32, 32),
  );
  await userEvent.setup().click(trigger);
  const menu = screen.getByRole("menu");
  expect(Number.parseFloat(menu.style.left)).toBe(window.innerWidth - 132);
  expect(Number.parseFloat(menu.style.width)).toBe(124);
});
