/** 明确本地字段校验保留在输入附近，避免错误Toast吞掉仍需修正的草稿提示。 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MappingEditor } from "./MappingEditor";

afterEach(cleanup);
it("重复映射字段就地报错，保留未应用名称且不覆盖既有绑定", () => {
  const changed = vi.fn();
  const view = render(
    <MappingEditor
      label="输入映射"
      value={{ account: "input.account" }}
      valueLabel="来源"
      disabled={false}
      onChange={changed}
    />,
  );
  const name = screen.getByLabelText("输入映射新字段");
  fireEvent.change(name, { target: { value: "account" } });
  fireEvent.click(screen.getByRole("button", { name: "添加字段" }));
  expect(screen.getByRole("alert")).toHaveTextContent("此字段已存在");
  expect(view.container).toContainElement(screen.getByRole("alert"));
  expect(name).toHaveValue("account");
  expect(changed).not.toHaveBeenCalled();
});
