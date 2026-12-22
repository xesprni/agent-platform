/** 共享控件保持表单语义，用站内反馈替代浏览器提示气泡。 */
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { RefreshCw } from "lucide-react";
import {
  Button,
  Checkbox,
  Disclosure,
  Drawer,
  Field,
  IconButton,
  Input,
  Textarea,
  Tooltip,
} from "./ui";
import { ModalSurface } from "./overlay/ModalSurface";

afterEach(cleanup);

it("按钮默认不提交，loading防重，submit显式提交且禁用态可访问", async () => {
  const user = userEvent.setup();
  const submit = vi.fn((event: React.FormEvent) => event.preventDefault());
  const action = vi.fn();
  render(
    <form onSubmit={submit}>
      <Button>辅助</Button>
      <Button type="submit">保存</Button>
      <Button loading onClick={action}>
        等待
      </Button>
    </form>,
  );
  await user.click(screen.getByRole("button", { name: "辅助" }));
  expect(submit).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "保存" }));
  expect(submit).toHaveBeenCalledOnce();
  expect(screen.getByRole("button", { name: "等待" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "等待" })).toHaveAttribute(
    "aria-busy",
    "true",
  );
  expect(action).not.toHaveBeenCalled();
});

it("输入和多行约束拦截原生气泡，显示中文错误并在修正后清除", async () => {
  const user = userEvent.setup();
  render(
    <>
      <Field label="邮箱" hint="输入有效邮箱">
        <Input required type="email" />
      </Field>
      <Field label="原因">
        <Textarea required />
      </Field>
      <Checkbox label="允许执行" />
    </>,
  );
  const email = screen.getByRole("textbox", { name: "邮箱" });
  expect(fireEvent.invalid(email)).toBe(false);
  expect(email).toHaveAccessibleDescription("输入有效邮箱 请填写此字段。");
  expect(email).toHaveAttribute("aria-invalid", "true");
  await user.type(email, "a@example.com");
  expect(email).not.toHaveAttribute("aria-invalid");
  expect(email).toHaveAccessibleDescription("输入有效邮箱");
  const reason = screen.getByRole("textbox", { name: "原因" });
  expect(fireEvent.invalid(reason)).toBe(false);
  expect(reason).toHaveAccessibleDescription("请填写此字段。");
  await user.type(reason, "已确认");
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  await user.click(screen.getByRole("checkbox", { name: "允许执行" }));
  expect(screen.getByRole("checkbox", { name: "允许执行" })).toBeChecked();
});

it("图标按钮使用自绘提示与可访问名称，不生成title，提示位于最近dialog", async () => {
  const user = userEvent.setup();
  render(
    <ModalSurface labelledBy="title" dismissible onClose={vi.fn()}>
      <h2 id="title">任务</h2>
      <Button>开始</Button>
      <IconButton label="刷新列表">
        <RefreshCw size={14} />
      </IconButton>
    </ModalSurface>,
  );
  const refresh = screen.getByRole("button", { name: "刷新列表" });
  expect(refresh).not.toHaveAttribute("title");
  await user.hover(refresh);
  expect(
    await within(screen.getByRole("dialog")).findByRole("tooltip"),
  ).toHaveTextContent("刷新列表");
  await user.unhover(refresh);
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  await user.tab();
  expect(refresh).toHaveFocus();
  await screen.findByRole("tooltip");
  expect(refresh).toHaveAccessibleDescription("刷新列表");
});

it("Drawer内焦点所属提示优先消费Escape，再次Escape才关闭任务", async () => {
  const user = userEvent.setup();
  const close = vi.fn();
  render(
    <Drawer open title="辅助任务" onClose={close}>
      <IconButton label="刷新证据">
        <RefreshCw size={14} />
      </IconButton>
    </Drawer>,
  );
  const refresh = screen.getByRole("button", { name: "刷新证据" });
  await user.tab();
  expect(refresh).toHaveFocus();
  expect(await screen.findByRole("tooltip")).toHaveTextContent("刷新证据");
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  expect(close).not.toHaveBeenCalled();
  expect(refresh).toHaveFocus();
  await user.keyboard("{Escape}");
  expect(close).toHaveBeenCalledOnce();
});

it("悬停非聚焦说明不会抢占其它输入的Escape", async () => {
  const user = userEvent.setup();
  const close = vi.fn();
  render(
    <Drawer open title="辅助任务" onClose={close}>
      <Tooltip content="固定摘要">
        <code>摘要</code>
      </Tooltip>
      <Input aria-label="查询" />
    </Drawer>,
  );
  await user.click(screen.getByRole("textbox", { name: "查询" }));
  await user.hover(screen.getByText("摘要"));
  expect(await screen.findByRole("tooltip")).toHaveTextContent("固定摘要");
  await user.keyboard("{Escape}");
  expect(close).toHaveBeenCalledOnce();
});

it("父级重置受控值或移除约束后清除旧站内校验错误", () => {
  const view = render(
    <>
      <Input
        aria-label="邮箱"
        required
        type="email"
        value=""
        onChange={vi.fn()}
      />
      <Textarea aria-label="原因" required value="" onChange={vi.fn()} />
    </>,
  );
  const email = screen.getByRole("textbox", { name: "邮箱" });
  const reason = screen.getByRole("textbox", { name: "原因" });
  fireEvent.invalid(email);
  fireEvent.invalid(reason);
  expect(screen.getAllByRole("alert")).toHaveLength(2);
  view.rerender(
    <>
      <Input
        aria-label="邮箱"
        required
        type="email"
        value="a@example.com"
        onChange={vi.fn()}
      />
      <Textarea aria-label="原因" value="" onChange={vi.fn()} />
    </>,
  );
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(email).not.toHaveAttribute("aria-invalid");
  expect(reason).not.toHaveAttribute("aria-invalid");
});

it("无效提交展开隐藏参数，并聚焦第一个无效字段而非最后一个", async () => {
  const user = userEvent.setup();
  const submit = vi.fn((event: React.FormEvent) => event.preventDefault());
  render(
    <form onSubmit={submit}>
      <Disclosure title="高级参数">
        <Input aria-label="连接名称" required />
        <Textarea aria-label="原因" required />
      </Disclosure>
      <Button type="submit">保存</Button>
    </form>,
  );
  await user.click(screen.getByRole("button", { name: "保存" }));
  expect(submit).not.toHaveBeenCalled();
  expect(screen.getByRole("textbox", { name: "连接名称" })).toBeVisible();
  expect(screen.getByRole("textbox", { name: "连接名称" })).toHaveFocus();
  expect(screen.getAllByRole("alert")).toHaveLength(2);
});

it("父级拒绝受控输入时不会把尝试输入误标为校验成功", () => {
  render(
    <>
      <Input aria-label="名称" value="" required onChange={vi.fn()} />
      <Textarea aria-label="原因" value="" required onChange={vi.fn()} />
    </>,
  );
  const name = screen.getByRole("textbox", { name: "名称" });
  const reason = screen.getByRole("textbox", { name: "原因" });
  fireEvent.invalid(name);
  fireEvent.invalid(reason);
  fireEvent.change(name, { target: { value: "尝试更新" } });
  fireEvent.change(reason, { target: { value: "尝试更新" } });
  expect(name).toHaveValue("");
  expect(reason).toHaveValue("");
  expect(name).toHaveAttribute("aria-invalid", "true");
  expect(reason).toHaveAttribute("aria-invalid", "true");
  expect(screen.getAllByRole("alert")).toHaveLength(2);
});
