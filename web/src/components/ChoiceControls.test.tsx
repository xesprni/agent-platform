/** 选择行与开关只验证可观察意图，业务写入由页面自己的契约测试覆盖。 */
import { createRef, useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ChoiceRow, RowActions, Toggle } from "./ui";

afterEach(cleanup);

it("复选项关联标签、说明与错误，尾部按钮点击不改变选择", async () => {
  const onChange = vi.fn();
  const inspect = vi.fn();
  const ref = createRef<HTMLInputElement>();
  render(
    <ChoiceRow
      ref={ref}
      id="revision-2"
      label="修订 r2"
      description="历史修订，当前凭据已经验证。"
      error="请保留当前修订。"
      checked={false}
      onChange={onChange}
      trailing={<button onClick={inspect}>查看配置</button>}
    />,
  );
  const checkbox = screen.getByRole("checkbox", { name: "修订 r2" });
  expect(ref.current).toBe(checkbox);
  expect(checkbox).toHaveAttribute("id", "revision-2");
  expect(checkbox).toHaveAccessibleDescription(
    "历史修订，当前凭据已经验证。 请保留当前修订。",
  );
  expect(checkbox).toHaveAttribute("aria-invalid", "true");
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "查看配置" }));
  expect(inspect).toHaveBeenCalledTimes(1);
  expect(onChange).not.toHaveBeenCalled();
  expect(screen.getByRole("button").closest("label")).toBeNull();
  await user.click(screen.getByText("修订 r2"));
  expect(onChange).toHaveBeenCalledTimes(1);
  expect(checkbox).not.toBeChecked();
});

it("当前必选项保留原生禁用和表单名称，不影响独立查看入口", async () => {
  const onChange = vi.fn();
  const inspect = vi.fn();
  render(
    <ChoiceRow
      label="当前修订 r3"
      description="必选，轮换时必须验证。"
      name="revisions"
      value="3"
      checked
      disabled
      onChange={onChange}
      trailing={<button onClick={inspect}>查看当前配置</button>}
    />,
  );
  const checkbox = screen.getByRole("checkbox", { name: "当前修订 r3" });
  expect(checkbox).toBeChecked();
  expect(checkbox).toBeDisabled();
  expect(checkbox).toHaveAttribute("name", "revisions");
  await userEvent.setup().click(screen.getByText("当前修订 r3"));
  expect(onChange).not.toHaveBeenCalled();
  await userEvent.setup().click(screen.getByRole("button"));
  expect(inspect).toHaveBeenCalledTimes(1);
});

it("开关受控，点击只提出下一状态；pending和fieldset禁用阻止重复意图", async () => {
  const change = vi.fn();
  const { rerender } = render(
    <Toggle
      label="连接甲启用状态"
      hideLabel
      checked={false}
      onCheckedChange={change}
    />,
  );
  const control = screen.getByRole("switch", { name: "连接甲启用状态" });
  expect(control).toHaveAttribute("type", "button");
  expect(screen.getByText("停用")).toBeInTheDocument();
  await userEvent.setup().click(control);
  expect(change).toHaveBeenLastCalledWith(true);
  expect(control).not.toBeChecked();
  rerender(
    <Toggle
      label="连接甲启用状态"
      checked={false}
      pending
      onCheckedChange={change}
    />,
  );
  fireEvent.click(control);
  expect(control).toBeDisabled();
  expect(control).toHaveAttribute("aria-busy", "true");
  expect(change).toHaveBeenCalledTimes(1);
  rerender(
    <fieldset disabled>
      <Toggle label="连接甲启用状态" checked onCheckedChange={change} />
    </fieldset>,
  );
  await userEvent.setup().click(screen.getByRole("switch"));
  expect(change).toHaveBeenCalledTimes(1);
});

it("开关可由键盘和标签控制，说明不会进入名称，业务状态文字可覆盖", async () => {
  function Form() {
    const [checked, setChecked] = useState(false);
    return (
      <Toggle
        label="启用记忆"
        description="保存后生效"
        checked={checked}
        onCheckedChange={setChecked}
        stateLabel={checked ? "已开启" : "已关闭"}
      />
    );
  }
  render(<Form />);
  const control = screen.getByRole("switch", { name: "启用记忆" });
  const user = userEvent.setup();
  control.focus();
  await user.keyboard(" ");
  expect(control).toBeChecked();
  expect(control).toHaveAccessibleDescription("保存后生效");
  expect(screen.getByText("已开启")).toBeInTheDocument();
  await user.click(screen.getByText("启用记忆"));
  expect(control).not.toBeChecked();
});

it("同轮连续点击仅发出一次意图，下一轮仍可受控交互且不会提交表单", async () => {
  const change = vi.fn();
  const submit = vi.fn((event: React.FormEvent) => event.preventDefault());
  render(
    <form onSubmit={submit}>
      <Toggle label="启用连接" checked={false} onCheckedChange={change} />
    </form>,
  );
  const control = screen.getByRole("switch", { name: "启用连接" });
  act(() => {
    fireEvent.click(control);
    fireEvent.click(control);
  });
  expect(change).toHaveBeenCalledTimes(1);
  expect(control).not.toBeChecked();
  await act(async () => {});
  fireEvent.click(control);
  expect(change).toHaveBeenCalledTimes(2);
  expect(submit).not.toHaveBeenCalled();
});

it("行操作是独立命名组，兼容链接和图标菜单", () => {
  render(
    <RowActions label="连接甲操作">
      <a href="/connections/a">查看</a>
      <button aria-label="连接甲更多操作">…</button>
    </RowActions>,
  );
  const group = screen.getByRole("group", { name: "连接甲操作" });
  expect(group).toContainElement(screen.getByRole("link", { name: "查看" }));
  expect(group).not.toHaveClass("toolbar");
});
