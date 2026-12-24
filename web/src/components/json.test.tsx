/** 原始 JSON 的未应用文本独立于业务草稿，权威更新不能静默覆盖本地输入。 */
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import userEvent from "@testing-library/user-event";
import { CodeBlock, JsonEditor, JsonView } from "./json";
import type { JsonObject } from "../api/contracts";

afterEach(cleanup);

it("未闭合的长JSON字符串完整保留，超大证据降为原文并原样复制", async () => {
  const user = userEvent.setup();
  const copy = vi
    .spyOn(navigator.clipboard, "writeText")
    .mockResolvedValue(undefined);
  const unfinished = '"\\'.repeat(20_000);
  const view = render(<CodeBlock text={unfinished} language="json" />);
  expect(view.container.querySelector("code")).toHaveTextContent(unfinished);
  expect(
    view.container.querySelectorAll('[class^="json-token--"]'),
  ).toHaveLength(1);
  const large = JSON.stringify(
    Object.fromEntries(
      Array.from({ length: 10_000 }, (_, index) => [`field-${index}`, index]),
    ),
  );
  view.rerender(<CodeBlock text={large} language="json" />);
  expect(view.container.querySelector("code")?.textContent).toBe(large);
  expect(view.container.querySelector('[class^="json-token--"]')).toBeNull();
  await user.click(screen.getByRole("button", { name: "复制内容" }));
  expect(copy).toHaveBeenCalledWith(large);
  const dense = `[${Array.from({ length: 3_000 }, () => "1").join(",")}]`;
  view.rerender(<CodeBlock text={dense} language="json" />);
  expect(view.container.querySelector("code")?.textContent).toBe(dense);
  expect(view.container.querySelector('[class^="json-token--"]')).toBeNull();
});

it("格式化恢复已应用文本时真实解除dirty，不调用业务应用", async () => {
  const user = userEvent.setup();
  const dirty = vi.fn();
  const apply = vi.fn();
  render(
    <JsonEditor
      label="配置"
      value={{ limit: 1 }}
      onApply={apply}
      onDirtyChange={dirty}
    />,
  );
  const field = screen.getByLabelText("配置");
  fireEvent.change(field, { target: { value: '{"limit":1}' } });
  expect(dirty).toHaveBeenLastCalledWith(true);
  await user.click(screen.getByRole("button", { name: "格式化" }));
  expect(field).toHaveValue('{\n  "limit": 1\n}');
  expect(dirty).toHaveBeenLastCalledWith(false);
  expect(apply).not.toHaveBeenCalled();
});

it("业务schema抛错时就地显示错误并保留dirty，不逃逸为事件异常", async () => {
  const user = userEvent.setup();
  const dirty = vi.fn();
  render(
    <JsonEditor
      label="配置"
      value={{}}
      onApply={() => {
        throw new Error("阈值必须为正数");
      }}
      onDirtyChange={dirty}
    />,
  );
  const field = screen.getByLabelText("配置");
  fireEvent.change(field, { target: { value: '{"limit":-1}' } });
  await user.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(screen.getByRole("alert")).toHaveTextContent("阈值必须为正数");
  expect(field).toHaveValue('{"limit":-1}');
  expect(dirty).toHaveBeenLastCalledWith(true);
});

it("格式化只修改原始文本，复制保持文本和dirty，失败提供手动恢复说明", async () => {
  const user = userEvent.setup();
  const copy = vi
    .spyOn(navigator.clipboard, "writeText")
    .mockResolvedValue(undefined);
  const apply = vi.fn();
  const dirty = vi.fn();
  render(
    <JsonEditor
      label="配置"
      value={{}}
      onApply={apply}
      onDirtyChange={dirty}
    />,
  );
  const field = screen.getByLabelText("配置");
  fireEvent.change(field, { target: { value: '{"limit":5}' } });
  await user.click(screen.getByRole("button", { name: "格式化" }));
  expect(field).toHaveValue('{\n  "limit": 5\n}');
  expect(apply).not.toHaveBeenCalled();
  expect(dirty).toHaveBeenLastCalledWith(true);
  await user.click(screen.getByRole("button", { name: "复制配置" }));
  expect(copy).toHaveBeenCalledWith('{\n  "limit": 5\n}');
  copy.mockRejectedValueOnce(new Error("权限拒绝"));
  await user.click(screen.getByRole("button", { name: "复制配置" }));
  expect(screen.getByRole("alert")).toHaveTextContent("手动复制");
  expect(field).toHaveValue('{\n  "limit": 5\n}');
  expect(dirty).toHaveBeenLastCalledWith(true);
});

it("业务拒绝应用有效 JSON 时保留原始文本与 dirty，允许修正后再应用", async () => {
  const user = userEvent.setup();
  const dirty = vi.fn();
  const apply = vi.fn().mockReturnValueOnce(false).mockReturnValueOnce(true);
  render(
    <JsonEditor
      label="配置"
      value={{}}
      onApply={apply}
      onDirtyChange={dirty}
    />,
  );
  const field = screen.getByLabelText("配置");
  fireEvent.change(field, { target: { value: '{"limit":-1}' } });
  await user.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(field).toHaveValue('{"limit":-1}');
  expect(dirty).toHaveBeenLastCalledWith(true);
  fireEvent.change(field, { target: { value: '{"limit":5}' } });
  await user.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(apply).toHaveBeenLastCalledWith({ limit: 5 });
  expect(dirty).toHaveBeenLastCalledWith(false);
});

it("原始未应用文本和无效JSON都报告dirty，应用失败保留输入，修正应用后解除", async () => {
  const user = userEvent.setup();
  const dirty = vi.fn();
  const apply = vi.fn();
  render(
    <JsonEditor
      label="配置"
      value={{}}
      onApply={apply}
      onDirtyChange={dirty}
    />,
  );
  expect(dirty).toHaveBeenLastCalledWith(false);
  const field = screen.getByLabelText("配置");
  fireEvent.change(field, { target: { value: "{" } });
  expect(dirty).toHaveBeenLastCalledWith(true);
  await user.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(apply).not.toHaveBeenCalled();
  expect(field).toHaveValue("{");
  expect(field).toHaveAccessibleDescription("请输入有效 JSON 对象。");
  expect(dirty).toHaveBeenLastCalledWith(true);
  fireEvent.change(field, { target: { value: '{"limit":5}' } });
  await user.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(apply).toHaveBeenCalledWith({ limit: 5 });
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(dirty).toHaveBeenLastCalledWith(false);
});

it("等价value重建不抹掉未应用文本，恢复原始文本会解除dirty", () => {
  const dirty = vi.fn();
  const view = render(
    <JsonEditor
      label="配置"
      value={{ limit: 1 }}
      onApply={vi.fn()}
      onDirtyChange={dirty}
    />,
  );
  const field = screen.getByLabelText("配置");
  const original = '{\n  "limit": 1\n}';
  fireEvent.change(field, { target: { value: '{"limit":1}' } });
  expect(dirty).toHaveBeenLastCalledWith(true);
  view.rerender(
    <JsonEditor
      label="配置"
      value={{ limit: 1 }}
      onApply={vi.fn()}
      onDirtyChange={dirty}
    />,
  );
  expect(field).toHaveValue('{"limit":1}');
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
  fireEvent.change(field, { target: { value: original } });
  expect(dirty).toHaveBeenLastCalledWith(false);
});

it("干净文本同步权威变化，dirty文本保留并由显式使用最新配置清除", async () => {
  const user = userEvent.setup();
  const dirty = vi.fn();
  const apply = vi.fn();
  const view = render(
    <JsonEditor
      label="配置"
      value={{ limit: 1 }}
      onApply={apply}
      onDirtyChange={dirty}
    />,
  );
  const field = screen.getByLabelText("配置");
  view.rerender(
    <JsonEditor
      label="配置"
      value={{ limit: 2 }}
      onApply={apply}
      onDirtyChange={dirty}
    />,
  );
  expect(field).toHaveValue('{\n  "limit": 2\n}');
  expect(dirty).toHaveBeenLastCalledWith(false);
  fireEvent.change(field, { target: { value: "无效但必须保留" } });
  await user.click(screen.getByRole("button", { name: "应用本地配置" }));
  view.rerender(
    <JsonEditor
      label="配置"
      value={{ limit: 3 }}
      onApply={apply}
      onDirtyChange={dirty}
    />,
  );
  expect(field).toHaveValue("无效但必须保留");
  expect(screen.getByRole("status")).toHaveTextContent("配置已更新");
  expect(dirty).toHaveBeenLastCalledWith(true);
  await user.click(screen.getByRole("button", { name: "使用最新配置" }));
  await user.click(screen.getByRole("button", { name: "保留本地输入" }));
  expect(field).toHaveValue("无效但必须保留");
  expect(dirty).toHaveBeenLastCalledWith(true);
  await user.click(screen.getByRole("button", { name: "使用最新配置" }));
  await user.click(
    screen.getByRole("button", { name: "放弃输入并使用最新配置" }),
  );
  expect(field).toHaveValue('{\n  "limit": 3\n}');
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
  expect(dirty).toHaveBeenLastCalledWith(false);
  expect(apply).not.toHaveBeenCalled();
});

it("应用后的受控value同步与下一次输入各自保留正确dirty，卸载解除原始来源", async () => {
  const user = userEvent.setup();
  const dirty = vi.fn();
  function Example() {
    const [value, setValue] = useState<JsonObject>({});
    return (
      <JsonEditor
        label="配置"
        value={value}
        onApply={setValue}
        onDirtyChange={dirty}
      />
    );
  }
  const view = render(<Example />);
  const field = screen.getByLabelText("配置");
  fireEvent.change(field, { target: { value: '{"nested":{"limit":2}}' } });
  await user.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(field).toHaveValue('{\n  "nested": {\n    "limit": 2\n  }\n}');
  expect(dirty).toHaveBeenLastCalledWith(false);
  fireEvent.change(field, { target: { value: "另一段尚未应用文本" } });
  expect(dirty).toHaveBeenLastCalledWith(true);
  view.unmount();
  expect(dirty).toHaveBeenLastCalledWith(false);
});

it("放弃确认期间权威值再次变化作废旧确认，保留原始文本", async () => {
  const user = userEvent.setup();
  const dirty = vi.fn();
  const apply = vi.fn();
  const view = render(
    <JsonEditor
      label="配置"
      value={{ revision: 1 }}
      onApply={apply}
      onDirtyChange={dirty}
    />,
  );
  const field = screen.getByLabelText("配置");
  fireEvent.change(field, { target: { value: "原始输入" } });
  view.rerender(
    <JsonEditor
      label="配置"
      value={{ revision: 2 }}
      onApply={apply}
      onDirtyChange={dirty}
    />,
  );
  await user.click(screen.getByRole("button", { name: "使用最新配置" }));
  expect(screen.getByRole("alertdialog")).toBeVisible();
  view.rerender(
    <JsonEditor
      label="配置"
      value={{ revision: 3 }}
      onApply={apply}
      onDirtyChange={dirty}
    />,
  );
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  expect(field).toHaveValue("原始输入");
  expect(dirty).toHaveBeenLastCalledWith(true);
  expect(apply).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "使用最新配置" }));
  await user.click(
    screen.getByRole("button", { name: "放弃输入并使用最新配置" }),
  );
  expect(field).toHaveValue('{\n  "revision": 3\n}');
  expect(dirty).toHaveBeenLastCalledWith(false);
});

it("切换原文和结构视图复用同一份 JSON 快照", () => {
  const toJSON = vi.fn(() => ({ answer: 42 }));
  render(<JsonView value={{ toJSON }} />);
  fireEvent.click(screen.getByRole("button", { name: "原文视图" }));
  expect(screen.getByText("42")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "结构视图" }));
  expect(toJSON).toHaveBeenCalledOnce();
});
