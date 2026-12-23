/** 自绘选择器以用户可观察的受控值、键盘、校验和模态边界为契约。 */
import { useState } from "react";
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
import {
  createMemoryRouter,
  RouterProvider,
  useLocation,
} from "react-router-dom";
import userEvent from "@testing-library/user-event";
import {
  Button,
  Disclosure,
  Field,
  Select,
  type SelectChangeEvent,
} from "./ui";
import { ModalSurface, OverlayActivityScope } from "./overlay/ModalSurface";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("保留工作视图POP关闭会话列表，forward不重开旧周期且保留受控值", async () => {
  const change = vi.fn();
  function Workspace() {
    const location = useLocation();
    const active = location.search === "?view=chat";
    const [value, setValue] = useState("b");
    return (
      <OverlayActivityScope active={active}>
        <section hidden={!active}>
          <Select
            aria-label="会话"
            name="thread"
            value={value}
            onChange={(event) => {
              change(event);
              setValue(event.target.value);
            }}
            options={[
              { value: "a", label: "会话一" },
              { value: "b", label: "会话二" },
            ]}
          />
        </section>
      </OverlayActivityScope>
    );
  }
  const router = createMemoryRouter([{ path: "/", element: <Workspace /> }], {
    initialEntries: ["/?view=overview", "/?view=chat"],
    initialIndex: 1,
  });
  render(<RouterProvider router={router} />);
  const trigger = screen.getByRole("combobox", { name: "会话" });
  fireEvent.click(trigger);
  expect(screen.getByRole("listbox")).toBeVisible();
  const focus = vi.spyOn(trigger, "focus");
  await act(async () => router.navigate(-1));
  expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  expect(trigger).toHaveAttribute("aria-expanded", "false");
  fireEvent.keyDown(trigger, { key: "ArrowDown" });
  fireEvent.click(trigger);
  expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  expect(focus).not.toHaveBeenCalled();
  expect(change).not.toHaveBeenCalled();
  expect(document.querySelector('input[name="thread"]')).toHaveValue("b");
  await act(async () => router.navigate(1));
  expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  expect(trigger).toHaveTextContent("会话二");
  fireEvent.click(trigger);
  fireEvent.click(screen.getByRole("option", { name: "会话一" }));
  expect(trigger).toHaveTextContent("会话一");
});

it("声明式分组显示标题并继承禁用，搜索后仍保留组名和固定选中标记", async () => {
  render(
    <Select aria-label="模型连接" value="b" searchable onChange={vi.fn()}>
      <optgroup label="生产环境" disabled>
        <option value="a">生产模型</option>
      </optgroup>
      <optgroup label="验证环境">
        <option value="b">验证模型</option>
      </optgroup>
    </Select>,
  );
  const user = userEvent.setup();
  await user.click(screen.getByRole("combobox", { name: "模型连接" }));
  expect(screen.getByText("生产环境")).toBeInTheDocument();
  expect(
    within(screen.getByRole("group", { name: "生产环境" })).getByRole(
      "option",
      {
        name: "生产模型",
      },
    ),
  ).toHaveAttribute("aria-disabled", "true");
  expect(screen.getByRole("option", { name: "生产模型" })).toHaveAttribute(
    "aria-disabled",
    "true",
  );
  expect(screen.getByRole("option", { name: "验证模型" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  await user.type(screen.getByRole("combobox", { name: "搜索选项" }), "验证");
  expect(screen.queryByText("生产环境")).not.toBeInTheDocument();
  expect(screen.getByText("验证环境")).toBeInTheDocument();
});

it("保留option迁移接口和受控值，键盘跳过禁用项并提供具名事件", async () => {
  const user = userEvent.setup();
  const change = vi.fn();
  function Example() {
    const [value, setValue] = useState("b");
    return (
      <Field label="状态">
        <Select
          name="status"
          value={value}
          onChange={(event) => {
            change(event);
            setValue(event.currentTarget.value);
          }}
        >
          <option value="a" disabled>
            不可选择
          </option>
          <>
            <option value="b">等待</option>
            <option value="c">完成</option>
          </>
        </Select>
      </Field>
    );
  }
  const { container } = render(<Example />);
  const trigger = screen.getByRole("combobox", { name: "状态" });
  await user.click(trigger);
  expect(screen.getByRole("listbox")).toHaveFocus();
  await user.keyboard("{ArrowDown}{Enter}");
  expect(change).toHaveBeenCalledWith({
    target: { value: "c", name: "status" },
    currentTarget: { value: "c", name: "status" },
  } satisfies SelectChangeEvent);
  expect(trigger).toHaveTextContent("完成");
  expect(trigger).toHaveFocus();
  expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  expect(container.querySelector("select")).toBeNull();
  await user.keyboard("{ArrowUp}{Home}{Enter}");
  expect(trigger).toHaveTextContent("等待");
});

it("搜索label/value/别名，保留未知旧值且不会擅自更新受控状态", async () => {
  const user = userEvent.setup();
  const change = vi.fn();
  render(
    <Field label="时区">
      <Select
        value="Legacy/Zone"
        searchable
        onChange={change}
        searchPlaceholder="搜索时区"
        options={[
          { value: "UTC", label: "UTC", keywords: "协调世界时" },
          {
            value: "Asia/Shanghai",
            label: "中国标准时间",
            keywords: "北京时间",
          },
          { value: "Asia/Hong_Kong", label: "香港时间", disabled: true },
        ]}
      />
    </Field>,
  );
  const trigger = screen.getByRole("combobox", { name: "时区" });
  expect(trigger).toHaveTextContent("Legacy/Zone");
  await user.click(trigger);
  const search = screen.getByRole("combobox", { name: "搜索时区" });
  expect(search).toHaveFocus();
  await user.type(search, "北京");
  expect(screen.getAllByRole("option")).toHaveLength(1);
  await user.keyboard("{Enter}");
  expect(change).toHaveBeenCalledWith(
    expect.objectContaining({
      target: { value: "Asia/Shanghai", name: undefined },
    }),
  );
  expect(trigger).toHaveTextContent("Legacy/Zone");
  await user.click(trigger);
  await user.type(screen.getByRole("combobox", { name: "搜索时区" }), "不存在");
  expect(screen.getByRole("status")).toHaveTextContent("没有匹配");
  await user.keyboard("{Escape}");
  expect(trigger).toHaveFocus();
});

it("dialog内portal的Escape先关选择器，Tab继续父层顺序并保留末端循环", async () => {
  const user = userEvent.setup();
  const close = vi.fn();
  render(
    <ModalSurface labelledBy="dialog-title" dismissible onClose={close}>
      <h2 id="dialog-title">编辑任务</h2>
      <Button>首项</Button>
      <Field label="选项">
        <Select value="a">
          <option value="a">甲</option>
          <option value="b">乙</option>
        </Select>
      </Field>
      <Button>末项</Button>
    </ModalSurface>,
  );
  const trigger = screen.getByRole("combobox", { name: "选项" });
  await user.click(trigger);
  expect(within(screen.getByRole("dialog")).getByRole("listbox")).toBeVisible();
  await user.keyboard("{Escape}");
  expect(close).not.toHaveBeenCalled();
  expect(trigger).toHaveFocus();
  await user.click(trigger);
  await user.tab();
  expect(screen.getByRole("button", { name: "末项" })).toHaveFocus();
  await user.tab();
  expect(screen.getByRole("button", { name: "首项" })).toHaveFocus();
  await user.keyboard("{Escape}");
  expect(close).toHaveBeenCalledOnce();
});

it("required不弹出原生气泡，缺值阻止提交并显示站内错误", async () => {
  const user = userEvent.setup();
  const submit = vi.fn((event: React.FormEvent) => event.preventDefault());
  render(
    <form onSubmit={submit}>
      <Field label="连接">
        <Select name="connection" required value="">
          <option value="">请选择</option>
          <option value="a">连接甲</option>
        </Select>
      </Field>
      <Button type="submit">保存</Button>
    </form>,
  );
  await user.click(screen.getByRole("button", { name: "保存" }));
  expect(submit).not.toHaveBeenCalled();
  expect(screen.getByRole("alert")).toHaveTextContent("请选择一个选项");
  expect(screen.getByRole("combobox", { name: "连接" })).toHaveFocus();
});

it("继承fieldset禁用并关闭已打开的portal，失效选项不能迟到写入", async () => {
  const user = userEvent.setup();
  const change = vi.fn();
  const view = render(
    <fieldset>
      <Field label="连接">
        <Select value="a" onChange={change}>
          <option value="a">连接甲</option>
          <option value="b">连接乙</option>
        </Select>
      </Field>
    </fieldset>,
  );
  await user.click(screen.getByRole("combobox", { name: "连接" }));
  const oldOption = screen.getByRole("option", { name: "连接乙" });
  view.rerender(
    <fieldset disabled>
      <Field label="连接">
        <Select value="a" onChange={change}>
          <option value="a">连接甲</option>
          <option value="b">连接乙</option>
        </Select>
      </Field>
    </fieldset>,
  );
  fireEvent.click(oldOption);
  await waitFor(() =>
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument(),
  );
  expect(change).not.toHaveBeenCalled();
  expect(screen.getByRole("combobox", { name: "连接" })).toBeDisabled();
});

it("父级受控值恢复有效后清除required错误", () => {
  const view = render(
    <Select
      aria-label="连接"
      required
      value=""
      options={[{ value: "a", label: "连接甲" }]}
    />,
  );
  const trigger = screen.getByRole("combobox", { name: "连接" });
  const validation = view.container.querySelector("input");
  expect(validation).not.toBeNull();
  if (validation) fireEvent.invalid(validation);
  expect(screen.getByRole("alert")).toBeVisible();
  view.rerender(
    <Select
      aria-label="连接"
      required
      value="a"
      options={[{ value: "a", label: "连接甲" }]}
    />,
  );
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(trigger).not.toHaveAttribute("aria-invalid");
});

it("父级拒绝选择时保留真实空值的required错误", async () => {
  const user = userEvent.setup();
  const change = vi.fn();
  render(
    <form>
      <Select
        aria-label="连接"
        required
        value=""
        onChange={change}
        options={[{ value: "a", label: "连接甲" }]}
      />
      <Button type="submit">保存</Button>
    </form>,
  );
  await user.click(screen.getByRole("button", { name: "保存" }));
  await user.click(screen.getByRole("combobox", { name: "连接" }));
  await user.click(screen.getByRole("option", { name: "连接甲" }));
  expect(change).toHaveBeenCalledOnce();
  expect(screen.getByRole("combobox", { name: "连接" })).toHaveAttribute(
    "aria-invalid",
    "true",
  );
  expect(screen.getByRole("alert")).toBeVisible();
});

it("隐藏的required选择器展开后可聚焦，跨对象卸载不保留旧portal", async () => {
  const user = userEvent.setup();
  function Example({ resource }: { resource: string }) {
    return (
      <form>
        <Disclosure title="高级参数">
          <Select
            key={resource}
            aria-label="连接"
            required
            value=""
            options={[{ value: "a", label: "连接甲" }]}
          />
        </Disclosure>
        <Button type="submit">保存</Button>
      </form>
    );
  }
  const view = render(<Example resource="first" />);
  await user.click(screen.getByRole("button", { name: "保存" }));
  const trigger = screen.getByRole("combobox", { name: "连接" });
  expect(trigger).toBeVisible();
  expect(trigger).toHaveFocus();
  await user.click(trigger);
  const oldList = screen.getByRole("listbox");
  view.rerender(<Example resource="next" />);
  expect(oldList).not.toBeInTheDocument();
  expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  expect(screen.getByRole("combobox", { name: "连接" })).toHaveAttribute(
    "aria-expanded",
    "false",
  );
});

it("内部列表已限高时仍按完整内容翻转，不把裁切后的高度当作全部选项", async () => {
  render(
    <Select
      aria-label="长列表"
      value="a"
      options={[
        { value: "a", label: "连接甲", group: "当前连接" },
        { value: "b", label: "连接乙", group: "其他连接" },
      ]}
    />,
  );
  const trigger = screen.getByRole("combobox", { name: "长列表" });
  vi.spyOn(trigger, "getBoundingClientRect").mockReturnValue(
    new DOMRect(220, 500, 220, 32),
  );
  await userEvent.setup().click(trigger);
  const listbox = screen.getByRole("listbox");
  const popup = listbox.closest<HTMLElement>(".ui-select__popup");
  if (!popup) throw new Error("选择列表缺少弹层容器");
  vi.spyOn(popup, "getBoundingClientRect").mockReturnValue(
    new DOMRect(0, 0, 220, 100),
  );
  vi.spyOn(popup, "scrollHeight", "get").mockReturnValue(100);
  vi.spyOn(listbox, "clientHeight", "get").mockReturnValue(90);
  vi.spyOn(listbox, "scrollHeight", "get").mockReturnValue(700);
  fireEvent(window, new Event("resize"));
  expect(Number.parseFloat(popup.style.top)).toBe(176);
  expect(Number.parseFloat(popup.style.maxHeight)).toBe(320);
});

it("长列表按窗口挂载，跨组键盘导航与搜索保持焦点和全局位置", () => {
  const options = Array.from({ length: 1000 }, (_, value) => ({
    value,
    label: "项" + value,
    group: value < 500 ? "甲" : "乙",
    disabled: value === 998,
  }));
  const change = vi.fn();
  render(<Select searchable value={650} options={options} onChange={change} />);
  fireEvent.click(screen.getByRole("combobox"));
  const search = screen.getByRole("combobox", { name: "搜索选项" });
  const list = screen.getByRole("listbox");
  expect(screen.getAllByRole("option").length).toBeLessThan(30);
  expect(screen.getByRole("option", { selected: true })).toHaveTextContent(
    "项650",
  );
  fireEvent.scroll(list, { target: { scrollTop: 0 } });
  expect(screen.getByRole("option", { name: "项0" })).toHaveAttribute(
    "aria-posinset",
    "1",
  );
  fireEvent.keyDown(search, { key: "End" });
  const last = screen.getByRole("option", { name: "项999" });
  expect(search).toHaveAttribute("aria-activedescendant", last.id);
  expect(last).toHaveAttribute("aria-setsize", "1000");
  fireEvent.keyDown(search, { key: "ArrowUp" });
  expect(search).toHaveAttribute(
    "aria-activedescendant",
    screen.getByRole("option", { name: "项997" }).id,
  );
  fireEvent.change(search, { target: { value: "项25" } });
  expect(search).toHaveFocus();
  fireEvent.keyDown(search, { key: "Enter" });
  expect(change.mock.calls[0][0].target.value).toBe("25");
});

it("列表内部滚动不重定位，外部连续滚动按帧合并", async () => {
  render(
    <Select value="a">
      <option value="a">甲</option>
    </Select>,
  );
  const trigger = screen.getByRole("combobox");
  fireEvent.click(trigger);
  const bounds = vi.spyOn(trigger, "getBoundingClientRect");
  fireEvent.scroll(screen.getByRole("listbox"));
  await act(
    () =>
      new Promise<void>((resolve) => requestAnimationFrame(() => resolve())),
  );
  expect(bounds).not.toHaveBeenCalled();
  fireEvent.scroll(window);
  fireEvent.scroll(window);
  await act(
    () =>
      new Promise<void>((resolve) => requestAnimationFrame(() => resolve())),
  );
  expect(bounds).toHaveBeenCalledOnce();
});

it("仅打开且拥有 fieldset 祖先时观察禁用变化，关闭后释放", async () => {
  const observer = vi.spyOn(MutationObserver.prototype, "observe");
  const disconnect = vi.spyOn(MutationObserver.prototype, "disconnect");
  const { container } = render(
    <fieldset>
      <Select value="a">
        <option value="a">甲</option>
      </Select>
    </fieldset>,
  );
  const fieldset = container.querySelector("fieldset");
  if (!fieldset) throw new Error("未找到字段组");
  const observed = () =>
    observer.mock.calls.some(([node]) => node === fieldset);
  expect(observed()).toBe(false);
  fireEvent.click(screen.getByRole("combobox"));
  expect(observed()).toBe(true);
  await act(async () => {
    fieldset.disabled = true;
  });
  expect(screen.getByRole("combobox")).toBeDisabled();
  expect(screen.queryByRole("listbox")).toBeNull();
  expect(disconnect).toHaveBeenCalled();
});
