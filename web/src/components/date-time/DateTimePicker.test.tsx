/** 单点基础控件独立覆盖实际Input校验与取消，不依赖范围按钮测试代替。 */
import { createRef, useState, type FormEvent } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Button, DateTimePicker, Field } from "../ui";
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("Field/ref落到真实Input，严格customValidity阻止提交且修正后单点清错", async () => {
  const ref = createRef<HTMLInputElement>();
  const submit = vi.fn();
  function Example() {
    const [value, setValue] = useState("2026-02-30 10:30");
    return (
      <form
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          submit();
        }}
      >
        <Field label="接收时间" hint="本地时间">
          <DateTimePicker
            ref={ref}
            required
            value={value}
            onChange={setValue}
          />
        </Field>
        <Button type="submit">应用</Button>
      </form>
    );
  }
  render(<Example />);
  const user = userEvent.setup();
  const input = screen.getByRole("textbox", { name: "接收时间" });
  expect(ref.current).toBe(input);
  expect(input).toHaveAttribute("type", "text");
  await user.click(screen.getByRole("button", { name: "应用" }));
  expect(submit).not.toHaveBeenCalled();
  expect(screen.getAllByRole("alert")).toHaveLength(1);
  expect(input).toHaveAccessibleDescription(/本地时间.*不是有效的本地日期时间/);
  fireEvent.change(input, { target: { value: "2026-02-28 10:30" } });
  expect(input).not.toHaveAttribute("aria-invalid");
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "应用" }));
  expect(submit).toHaveBeenCalledOnce();
});
it("父级拒绝受控更新不误清非法原值的有效性", () => {
  render(
    <Field label="接收时间">
      <DateTimePicker value="2026-02-30 10:30" onChange={vi.fn()} />
    </Field>,
  );
  const input = screen.getByRole("textbox", { name: "接收时间" });
  fireEvent.invalid(input);
  fireEvent.change(input, { target: { value: "2026-02-28 10:30" } });
  expect(input).toHaveValue("2026-02-30 10:30");
  expect(input).toHaveAttribute("aria-invalid", "true");
  expect(screen.getByRole("alert")).toHaveTextContent("不是有效的本地日期时间");
});
it("日历点击及时间Enter不提交外层，取消/Escape零变更，确定才回写", async () => {
  const change = vi.fn();
  const submit = vi.fn();
  render(
    <form
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <Field label="接收时间">
        <DateTimePicker value="2026-10-27 09:30:15.123" onChange={change} />
      </Field>
      <Button type="submit">应用</Button>
    </form>,
  );
  const user = userEvent.setup();
  const trigger = screen.getByRole("button", { name: "选择接收时间" });
  await user.click(trigger);
  await user.click(screen.getByRole("button", { name: "2026年10月28日" }));
  await user.click(screen.getByRole("textbox", { name: "时" }));
  await user.keyboard("{Enter}");
  expect(submit).not.toHaveBeenCalled();
  expect(change).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "取消" }));
  expect(change).not.toHaveBeenCalled();
  expect(trigger).toHaveFocus();
  await user.click(trigger);
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(change).not.toHaveBeenCalled();
  await user.click(trigger);
  await user.click(screen.getByRole("button", { name: "2026年10月28日" }));
  await user.click(screen.getByRole("button", { name: "确定" }));
  expect(change).toHaveBeenCalledWith("2026-10-28 09:30:15.123");
  expect(submit).not.toHaveBeenCalled();
});
