/** 高级参数只改变可见性，收起后保留本地输入及验证入口。 */
import { useState } from "react";
import { afterEach, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Disclosure, Input } from "./ui";

afterEach(cleanup);

it("显式展开及收起保留字段挂载和草稿，默认不增加阅读负担", async () => {
  const user = userEvent.setup();
  function Example() {
    const [value, setValue] = useState("");
    return (
      <Disclosure title="高级参数" description="按需调整连接池和超时">
        <Input
          aria-label="池容量"
          value={value}
          onChange={(event) => setValue(event.target.value)}
        />
      </Disclosure>
    );
  }
  const { container } = render(<Example />);
  const trigger = screen.getByRole("button", { name: "高级参数" });
  expect(trigger).toHaveAttribute("aria-expanded", "false");
  expect(trigger).toHaveAccessibleDescription("按需调整连接池和超时");
  const field = container.querySelector("input");
  expect(field).toBeInTheDocument();
  expect(field).not.toBeVisible();
  await user.click(trigger);
  await user.type(screen.getByRole("textbox", { name: "池容量" }), "8");
  await user.click(trigger);
  expect(field).not.toBeVisible();
  await user.click(trigger);
  expect(screen.getByRole("textbox", { name: "池容量" })).toBe(field);
  expect(field).toHaveValue("8");
});

it("隐藏字段的约束失败会展开并呈现站内错误", () => {
  render(
    <Disclosure title="高级参数">
      <Input aria-label="连接名称" required />
    </Disclosure>,
  );
  const field = screen.getByLabelText("连接名称");
  fireEvent.invalid(field);
  expect(screen.getByRole("button", { name: "高级参数" })).toHaveAttribute(
    "aria-expanded",
    "true",
  );
  expect(screen.getByRole("alert")).toHaveTextContent("请填写此字段");
  expect(field).toBeVisible();
});
