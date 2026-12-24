/** 结构视图的折叠不能改变复制内容；编辑器收起仍保留未应用文本。 */
import { cleanup, fireEvent, screen } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { JsonEditor, JsonView } from "./json";
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
it("逐层对象数组支持键盘展开，整体收起后复制仍为完整JSON", async () => {
  const user = userEvent.setup();
  const write = vi
    .spyOn(navigator.clipboard, "writeText")
    .mockResolvedValue(undefined);
  const value = { input: { tags: ["保留完整证据"] } };
  render(<JsonView value={value} />);
  expect(screen.queryByText('"保留完整证据"')).toBeNull();
  const input = screen.getByRole("button", { name: "展开 input" });
  input.focus();
  await user.keyboard("{Enter}");
  await user.click(screen.getByRole("button", { name: "展开 tags" }));
  expect(screen.getByText('"保留完整证据"')).toBeVisible();
  await user.click(screen.getByRole("button", { name: "收起全部" }));
  expect(screen.queryByText('"保留完整证据"')).toBeNull();
  await user.click(screen.getByRole("button", { name: "复制内容" }));
  expect(write).toHaveBeenCalledWith(JSON.stringify(value, null, 2));
  await user.click(screen.getByRole("button", { name: "展开全部" }));
  expect(screen.getByText('"保留完整证据"')).toBeVisible();
});
it("大型结构限制DOM数量且不丢失完整原文", () => {
  const value = Array.from({ length: 1000 }, (_, index) => index);
  const view = render(<JsonView value={value} />);
  expect(
    view.container.querySelectorAll(".json-tree__row").length,
  ).toBeLessThanOrEqual(600);
  expect(screen.getByText(/已达到显示上限/)).toBeVisible();
  const large = { value: "字".repeat(100_001) };
  view.rerender(<JsonView value={large} />);
  expect(view.container.querySelector("code")?.textContent).toBe(
    JSON.stringify(large, null, 2),
  );
});
it("收起编辑器保留原始dirty文本，展开后可继续修正和应用", async () => {
  const user = userEvent.setup();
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
  const input = screen.getByLabelText("配置");
  fireEvent.change(input, { target: { value: '{"draft":' } });
  await user.click(screen.getByRole("button", { name: "收起编辑器" }));
  expect(input).not.toBeVisible();
  expect(dirty).toHaveBeenLastCalledWith(true);
  await user.click(screen.getByRole("button", { name: "展开编辑器" }));
  expect(input).toHaveValue('{"draft":');
  fireEvent.change(input, { target: { value: '{"draft":1}' } });
  await user.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(apply).toHaveBeenCalledWith({ draft: 1 });
});
