/** 一个下拉内统一编辑范围，验证真实草稿、滚动选择及取消/校验边界。 */
import { createRef, useState, type FormEvent } from "react";
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  Button,
  DateTimeRangePicker,
  Field,
  type DateTimeRangeValue,
} from "../ui";
import { ModalSurface, OverlayActivityScope } from "../overlay/ModalSurface";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.useRealTimers();
});
const initial: DateTimeRangeValue = {
  start: "2026-10-27 09:30:15.123456",
  end: "2026-10-28 10:31:16",
};
function Example({
  change = vi.fn(),
  submit = vi.fn(),
  value = initial,
}: {
  change?: (value: DateTimeRangeValue) => void;
  submit?: () => void;
  value?: DateTimeRangeValue;
}) {
  const [range, setRange] = useState(value);
  return (
    <form
      onSubmit={(event: FormEvent) => {
        event.preventDefault();
        submit();
      }}
    >
      <Field label="接收时间范围" hint="按浏览器本地时区选择">
        <DateTimeRangePicker
          value={range}
          onChange={(next) => {
            change(next);
            setRange(next);
          }}
        />
      </Field>
      <Button type="submit">应用范围</Button>
      <Button>外部动作</Button>
    </form>
  );
}
async function open() {
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "接收时间范围" }));
  return { user, panel: screen.getByRole("dialog", { name: "选择时间范围" }) };
}
it("外部摘要显示到秒，面板及原样确认保留微秒，非法文本原样展示", async () => {
  const change = vi.fn();
  const view = render(
    <Field label="接收时间范围">
      <DateTimeRangePicker value={initial} onChange={change} />
    </Field>,
  );
  const trigger = screen.getByRole("button", { name: "接收时间范围" });
  expect(trigger).toHaveTextContent(
    "2026-10-27 09:30:15 → 2026-10-28 10:31:16",
  );
  expect(trigger).not.toHaveTextContent(".123456");
  const { user, panel } = await open();
  expect(within(panel).getByRole("textbox", { name: "开始时间" })).toHaveValue(
    initial.start,
  );
  await user.click(within(panel).getByRole("button", { name: "确定范围" }));
  expect(change).toHaveBeenCalledExactlyOnceWith(initial);
  const invalid = "2026-02-30 09:30:15.123456";
  view.rerender(
    <Field label="接收时间范围">
      <DateTimeRangePicker
        value={{ start: invalid, end: "" }}
        onChange={change}
      />
    </Field>,
  );
  expect(trigger).toHaveTextContent(invalid);
  expect(change).toHaveBeenCalledOnce();
});
it("单一触发器打开单月历和活动端滚动列，确认一次回写两端而不提交外层", async () => {
  const change = vi.fn();
  const submit = vi.fn();
  render(<Example change={change} submit={submit} />);
  const { user, panel } = await open();
  expect(panel).not.toHaveAttribute("aria-modal");
  expect(within(panel).getAllByRole("grid")).toHaveLength(1);
  expect(within(panel).getAllByRole("listbox")).toHaveLength(3);
  expect(
    within(panel)
      .getByRole("listbox", { name: "开始小时" })
      .querySelectorAll('[role="option"]'),
  ).toHaveLength(24);
  expect(
    within(panel)
      .getByRole("listbox", { name: "开始分钟" })
      .querySelectorAll('[role="option"]'),
  ).toHaveLength(60);
  expect(change).not.toHaveBeenCalled();
  fireEvent.change(within(panel).getByRole("textbox", { name: "开始时间" }), {
    target: { value: "2026-10-27 08:11:12.123456" },
  });
  fireEvent.change(within(panel).getByRole("textbox", { name: "结束时间" }), {
    target: { value: "2026-10-29 09:12:13" },
  });
  await user.click(within(panel).getByRole("button", { name: "确定范围" }));
  expect(change).toHaveBeenCalledExactlyOnceWith({
    start: "2026-10-27 08:11:12.123456",
    end: "2026-10-29 09:12:13",
  });
  expect(submit).not.toHaveBeenCalled();
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "接收时间范围" })).toHaveFocus();
});
it.each(["取消", "Escape", "外点"])(
  "%s退出零提交，再打开保留原范围",
  async (kind) => {
    const change = vi.fn();
    render(<Example change={change} />);
    const { user, panel } = await open();
    fireEvent.change(within(panel).getByRole("textbox", { name: "开始时间" }), {
      target: { value: "2026-10-25 10:00:00" },
    });
    if (kind === "取消")
      await user.click(within(panel).getByRole("button", { name: "取消" }));
    else if (kind === "Escape") await user.keyboard("{Escape}");
    else await user.click(screen.getByRole("button", { name: "外部动作" }));
    expect(change).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "接收时间范围" }));
    expect(screen.getByRole("textbox", { name: "开始时间" })).toHaveValue(
      initial.start,
    );
  },
);
it("非法日期和微秒倒置都留在面板并保留文本；可空单边范围和整体清空", async () => {
  const change = vi.fn();
  render(<Example change={change} />);
  const { user, panel } = await open();
  const start = within(panel).getByRole("textbox", { name: "开始时间" });
  const end = within(panel).getByRole("textbox", { name: "结束时间" });
  fireEvent.change(start, { target: { value: "2026-02-30 10:00:00" } });
  await user.click(within(panel).getByRole("button", { name: "确定范围" }));
  expect(within(panel).getByRole("alert")).toHaveTextContent("开始时间");
  expect(start).toHaveValue("2026-02-30 10:00:00");
  fireEvent.change(start, { target: { value: "2026-10-27 10:00:00.123456" } });
  fireEvent.change(end, { target: { value: "2026-10-27 10:00:00.123455" } });
  await user.click(within(panel).getByRole("button", { name: "确定范围" }));
  expect(within(panel).getByRole("alert")).toHaveTextContent(
    "开始时间不能晚于结束时间",
  );
  expect(change).not.toHaveBeenCalled();
  fireEvent.change(end, { target: { value: "" } });
  await user.click(within(panel).getByRole("button", { name: "确定范围" }));
  expect(change).toHaveBeenLastCalledWith({
    start: "2026-10-27 10:00:00.123456",
    end: "",
  });
  await user.click(screen.getByRole("button", { name: "接收时间范围" }));
  await user.click(screen.getByRole("button", { name: "清空范围" }));
  expect(change).toHaveBeenLastCalledWith({ start: "", end: "" });
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});
it("滚轮、点击、键盘和真实scroll都更新同一端点秒值，毫秒后缀保留", async () => {
  const change = vi.fn();
  render(<Example change={change} />);
  const { user, panel } = await open();
  const second = within(panel).getByRole("listbox", { name: "开始秒" });
  expect(fireEvent.wheel(second, { deltaY: 100 })).toBe(false);
  expect(within(panel).getByRole("textbox", { name: "开始时间" })).toHaveValue(
    "2026-10-27 09:30:16.123456",
  );
  await user.click(within(second).getByRole("option", { name: "20" }));
  second.focus();
  await user.keyboard("{ArrowUp}");
  expect(within(panel).getByRole("textbox", { name: "开始时间" })).toHaveValue(
    "2026-10-27 09:30:19.123456",
  );
  fireEvent.scroll(second, { target: { scrollTop: 21 * 28 } });
  expect(within(panel).getByRole("textbox", { name: "开始时间" })).toHaveValue(
    "2026-10-27 09:30:21.123456",
  );
  expect(change).not.toHaveBeenCalled();
  await user.click(within(panel).getByRole("button", { name: "确定范围" }));
  expect(change).toHaveBeenLastCalledWith({
    ...initial,
    start: "2026-10-27 09:30:21.123456",
  });
});
it("两端共用三列时间，切换后各自保留修改并统一确认", async () => {
  const change = vi.fn();
  render(<Example change={change} />);
  const { user, panel } = await open();
  const startMinute = within(panel).getByRole("listbox", { name: "开始分钟" });
  await user.click(within(startMinute).getByRole("option", { name: "45" }));
  await user.click(within(panel).getByRole("button", { name: "结束" }));
  expect(within(panel).getAllByRole("listbox")).toHaveLength(3);
  expect(within(panel).queryByRole("listbox", { name: "开始分钟" })).toBeNull();
  const endMinute = within(panel).getByRole("listbox", { name: "结束分钟" });
  await user.click(within(endMinute).getByRole("option", { name: "07" }));
  await user.click(within(panel).getByRole("button", { name: "开始" }));
  expect(within(panel).getByRole("textbox", { name: "开始时间" })).toHaveValue(
    "2026-10-27 09:45:15.123456",
  );
  expect(within(panel).getByRole("textbox", { name: "结束时间" })).toHaveValue(
    "2026-10-28 10:07:16",
  );
  expect(change).not.toHaveBeenCalled();
  await user.click(within(panel).getByRole("button", { name: "确定范围" }));
  expect(change).toHaveBeenCalledExactlyOnceWith({
    start: "2026-10-27 09:45:15.123456",
    end: "2026-10-28 10:07:16",
  });
});
it("月份导航后保留单一日历Tab入口，方向/Page键和Enter选端点", async () => {
  render(<Example />);
  const { user, panel } = await open();
  await user.click(within(panel).getByRole("button", { name: "下个月" }));
  const day = within(panel).getByRole("button", { name: "2026年11月27日" });
  expect(day).toHaveAttribute("tabindex", "0");
  day.focus();
  await user.keyboard("{PageUp}{ArrowRight}{Enter}");
  expect(within(panel).getByRole("textbox", { name: "开始时间" })).toHaveValue(
    "2026-10-28 09:30:15.123456",
  );
  const tabDays = panel.querySelectorAll('[data-range-day][tabindex="0"]');
  expect(tabDays).toHaveLength(1);
});
it("同一父模态内范围Escape不关闭父层，隐藏活动性移除Portal", async () => {
  const close = vi.fn();
  function Surface({ active }: { active: boolean }) {
    return (
      <OverlayActivityScope active={active}>
        <ModalSurface labelledBy="task-title" dismissible onClose={close}>
          <h2 id="task-title">筛选任务</h2>
          <Example />
        </ModalSurface>
      </OverlayActivityScope>
    );
  }
  const view = render(<Surface active />);
  const { user } = await open();
  expect(screen.getAllByRole("dialog")).toHaveLength(2);
  await user.keyboard("{Escape}");
  expect(close).not.toHaveBeenCalled();
  expect(screen.getByRole("dialog", { name: "筛选任务" })).toBeVisible();
  await user.click(screen.getByRole("button", { name: "接收时间范围" }));
  view.rerender(<Surface active={false} />);
  expect(
    screen.queryByRole("dialog", { name: "选择时间范围" }),
  ).not.toBeInTheDocument();
  view.rerender(<Surface active />);
  expect(
    screen.queryByRole("dialog", { name: "选择时间范围" }),
  ).not.toBeInTheDocument();
});
it("禁用/只读不能打开，Field关联实际按钮且ref可聚焦；9999年不重复月历", async () => {
  const ref = createRef<HTMLButtonElement>();
  const change = vi.fn();
  const view = render(
    <Field label="范围" error="范围错误">
      <DateTimeRangePicker
        ref={ref}
        disabled
        value={initial}
        onChange={change}
      />
    </Field>,
  );
  expect(screen.getByRole("button", { name: "范围" })).toBeDisabled();
  expect(ref.current).toHaveAccessibleDescription("范围错误");
  view.rerender(
    <Field label="范围">
      <DateTimeRangePicker
        ref={ref}
        value={initial}
        onChange={change}
        readOnly
      />
    </Field>,
  );
  expect(ref.current).toBeDisabled();
  view.rerender(
    <Field label="范围">
      <DateTimeRangePicker
        ref={ref}
        value={{ start: "9999-12-20 00:00", end: "" }}
        onChange={change}
      />
    </Field>,
  );
  fireEvent.click(screen.getByRole("button", { name: "范围" }));
  expect(screen.getAllByRole("grid")).toHaveLength(1);
  expect(
    screen.getByRole("button", { name: "9999年12月20日" }),
  ).toHaveAttribute("tabindex", "0");
});
it("父fieldset停用会关闭已开面板，迟到确认不能绕过禁用", async () => {
  const change = vi.fn();
  function Example({ disabled }: { disabled: boolean }) {
    return (
      <fieldset disabled={disabled}>
        <Field label="接收时间范围">
          <DateTimeRangePicker value={initial} onChange={change} />
        </Field>
      </fieldset>
    );
  }
  const view = render(<Example disabled={false} />);
  const { panel } = await open();
  const confirm = within(panel).getByRole("button", { name: "确定范围" });
  view.rerender(<Example disabled />);
  // MutationObserver尚未清理Portal的同一事件轮次，提交仍须读取真实父禁用。
  expect(confirm).toBeInTheDocument();
  fireEvent.click(confirm);
  expect(change).not.toHaveBeenCalled();
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  view.rerender(<Example disabled={false} />);
  expect(screen.queryByRole("dialog")).toBeNull();
});
it("父validator决定完整时刻顺序，旧DST折叠反序本地文本可不改值确认", async () => {
  const change = vi.fn();
  const validator = vi.fn(() => undefined);
  const value = { start: "2026-11-01 01:45:00", end: "2026-11-01 01:30:00" };
  render(
    <Field label="接收时间范围">
      <DateTimeRangePicker
        value={value}
        onChange={change}
        validateRange={validator}
      />
    </Field>,
  );
  const { user, panel } = await open();
  await user.click(within(panel).getByRole("button", { name: "确定范围" }));
  expect(validator).toHaveBeenCalledWith(value);
  expect(change).toHaveBeenCalledWith(value);
});

it("快捷按日历月clamp短月，点击时刻固定且只更新面板草稿", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-03-31T12:34:56"));
  const change = vi.fn();
  render(<Example change={change} />);
  const { user, panel } = await open();
  await user.click(within(panel).getByRole("button", { name: "最近一个月" }));
  expect(within(panel).getByRole("textbox", { name: "开始时间" })).toHaveValue(
    "2026-02-28 12:34:56",
  );
  expect(within(panel).getByRole("textbox", { name: "结束时间" })).toHaveValue(
    "2026-03-31 12:34:56",
  );
  await user.click(within(panel).getByRole("button", { name: "最近一周" }));
  expect(within(panel).getByRole("textbox", { name: "开始时间" })).toHaveValue(
    "2026-03-24 12:34:56",
  );
  expect(change).not.toHaveBeenCalled();
  await user.click(within(panel).getByRole("button", { name: "取消" }));
  await user.click(screen.getByRole("button", { name: "清空接收时间范围" }));
  expect(change).toHaveBeenCalledWith({ start: "", end: "" });
});

it("桌面单月末日方向键进入相邻月后仍有可见焦点日期", async () => {
  render(<Example value={{ start: "2026-10-31 09:30:00", end: "" }} />);
  const { user, panel } = await open();
  within(panel).getByRole("button", { name: "2026年10月31日" }).focus();
  await user.keyboard("{ArrowRight}");
  expect(
    within(panel).getByRole("button", { name: "2026年11月1日" }),
  ).toHaveFocus();
  await user.keyboard("{ArrowLeft}");
  expect(
    within(panel).getByRole("button", { name: "2026年10月31日" }),
  ).toHaveFocus();
});
