/** 输入校验留在字段附近；发送错误仍使用请求反馈，不清除未发送正文。 */
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ToastProvider } from "../../components/ui";
import { AgentMessageComposer } from "./AgentMessageComposer";

afterEach(cleanup);

it("非法JSON及非对象JSON关联输入、保留文本且不提交；修正后按原契约发送", async () => {
  const onSend = vi.fn(async () => undefined);
  render(
    <ToastProvider>
      <AgentMessageComposer structured disabled={false} onSend={onSend} />
    </ToastProvider>,
  );
  const json = screen.getByLabelText("结构化 JSON 输入");
  const text = screen.getByLabelText("附加说明（可选）");
  fireEvent.change(text, { target: { value: "未发送的说明" } });
  for (const value of ['{"pending":', "[]"]) {
    fireEvent.change(json, { target: { value } });
    fireEvent.click(screen.getByRole("button", { name: "发送" }));
    expect(json).toHaveValue(value);
    expect(json).toHaveAttribute("aria-invalid", "true");
    expect(json).toHaveAccessibleDescription(/请输入有效的 JSON 对象/);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(onSend).not.toHaveBeenCalled();
    expect(text).toHaveValue("未发送的说明");
  }
  fireEvent.change(json, { target: { value: '{"pending":true}' } });
  fireEvent.click(screen.getByRole("button", { name: "发送" }));
  expect(onSend).toHaveBeenCalledExactlyOnceWith({
    content: "未发送的说明",
    structured_input: { pending: true },
    idempotency_key: expect.any(String),
  });
  await waitFor(() => expect(json).toHaveValue("{}"));
});

it.each(["metaKey", "ctrlKey"])(
  "%s+Enter使用同一发送契约，普通Enter仍保留换行",
  async (modifier) => {
    const onSend = vi.fn(async () => undefined);
    render(
      <ToastProvider>
        <AgentMessageComposer
          structured={false}
          disabled={false}
          onSend={onSend}
        />
      </ToastProvider>,
    );
    const input = screen.getByLabelText("消息");
    fireEvent.change(input, { target: { value: "补充上下文" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(onSend).not.toHaveBeenCalled();
    fireEvent.keyDown(input, { key: "Enter", [modifier]: true });
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend).toHaveBeenCalledWith({
      content: "补充上下文",
      idempotency_key: expect.any(String),
    });
    await waitFor(() => expect(input).toHaveValue(""));
  },
);

it("中文组合、229兼容事件和长按不发送，进行中的重复快捷键不会再次提交", async () => {
  let finish = () => {};
  const pending = new Promise<void>((resolve) => {
    finish = resolve;
  });
  const onSend = vi.fn(() => pending);
  render(
    <ToastProvider>
      <AgentMessageComposer
        structured={false}
        disabled={false}
        onSend={onSend}
      />
    </ToastProvider>,
  );
  const input = screen.getByLabelText("消息");
  fireEvent.change(input, { target: { value: "纠正内容" } });
  fireEvent.compositionStart(input);
  fireEvent.keyDown(input, { key: "Enter", metaKey: true });
  fireEvent.compositionEnd(input);
  fireEvent.keyDown(input, { key: "Enter", metaKey: true, isComposing: true });
  fireEvent.keyDown(input, { key: "Enter", metaKey: true, keyCode: 229 });
  fireEvent.keyDown(input, { key: "Enter", metaKey: true, repeat: true });
  expect(onSend).not.toHaveBeenCalled();
  fireEvent.keyDown(input, { key: "Enter", metaKey: true });
  fireEvent.keyDown(input, { key: "Enter", metaKey: true });
  fireEvent.click(screen.getByRole("button", { name: "发送" }));
  expect(onSend).toHaveBeenCalledTimes(1);
  finish();
  await waitFor(() => expect(input).toHaveValue(""));
});

it("禁止发送时快捷键不能提交；失败保留输入及同一幂等键", async () => {
  const onSend = vi.fn(async () => {
    throw new Error("暂时无法受理");
  });
  const view = render(
    <ToastProvider>
      <AgentMessageComposer
        structured={false}
        disabled
        editingDisabled={false}
        onSend={onSend}
      />
    </ToastProvider>,
  );
  const input = screen.getByLabelText("消息");
  fireEvent.change(input, { target: { value: "不要遗漏这个条件" } });
  fireEvent.keyDown(input, { key: "Enter", metaKey: true });
  expect(onSend).not.toHaveBeenCalled();
  view.rerender(
    <ToastProvider>
      <AgentMessageComposer
        structured={false}
        disabled={false}
        onSend={onSend}
      />
    </ToastProvider>,
  );
  fireEvent.keyDown(input, { key: "Enter", metaKey: true });
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "发送" })).toBeEnabled(),
  );
  expect(input).toHaveValue("不要遗漏这个条件");
  fireEvent.click(screen.getByRole("button", { name: "发送" }));
  await waitFor(() => expect(onSend).toHaveBeenCalledTimes(2));
  expect(onSend.mock.calls[0]).toEqual(onSend.mock.calls[1]);
});

it("JSON会话的插队是自然语言，成功后保留原结构化草稿", async () => {
  const onSend = vi.fn(async () => undefined);
  const view = render(
    <ToastProvider>
      <AgentMessageComposer structured disabled={false} onSend={onSend} />
    </ToastProvider>,
  );
  fireEvent.change(screen.getByLabelText("结构化 JSON 输入"), {
    target: { value: '{"account":"保留草稿"}' },
  });
  view.rerender(
    <ToastProvider>
      <AgentMessageComposer
        structured
        mode="steering"
        disabled={false}
        onSend={onSend}
      />
    </ToastProvider>,
  );
  expect(screen.getByLabelText("结构化 JSON 输入")).not.toBeVisible();
  const input = screen.getByLabelText("纠正消息");
  fireEvent.change(input, { target: { value: "先检查余额" } });
  fireEvent.keyDown(input, { key: "Enter", metaKey: true });
  expect(onSend).toHaveBeenCalledWith({
    content: "先检查余额",
    idempotency_key: expect.any(String),
  });
  await waitFor(() => expect(input).toHaveValue(""));
  view.rerender(
    <ToastProvider>
      <AgentMessageComposer structured disabled={false} onSend={onSend} />
    </ToastProvider>,
  );
  expect(screen.getByLabelText("结构化 JSON 输入")).toHaveValue(
    '{"account":"保留草稿"}',
  );
});

it("空白文本快捷发送就地提示，不触发原生校验气泡或清除草稿", () => {
  const onSend = vi.fn(async () => undefined);
  render(
    <ToastProvider>
      <AgentMessageComposer
        structured={false}
        disabled={false}
        onSend={onSend}
      />
    </ToastProvider>,
  );
  const input = screen.getByLabelText("消息");
  fireEvent.change(input, { target: { value: "  \n" } });
  fireEvent.keyDown(input, { key: "Enter", metaKey: true });
  expect(input.closest("form")).toHaveAttribute("novalidate");
  expect(input).toHaveAccessibleDescription("请输入消息内容。");
  expect(input).toHaveAttribute("aria-invalid", "true");
  expect(input).toHaveValue("  \n");
  expect(onSend).not.toHaveBeenCalled();
});
