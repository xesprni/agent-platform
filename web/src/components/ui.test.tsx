import { expect, it, vi } from "vitest";
import { fireEvent, screen, cleanup } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import { afterEach } from "vitest";
import { JsonEditor } from "./ui";
afterEach(cleanup);
it("JSON 不合法时显示错误且不提交；修正后显式应用", () => {
  const apply = vi.fn();
  render(<JsonEditor label="配置" value={{}} onApply={apply} />);
  fireEvent.change(screen.getByLabelText("配置"), { target: { value: "[1]" } });
  fireEvent.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(screen.getByRole("alert")).toHaveTextContent("有效 JSON 对象");
  expect(apply).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("配置"), {
    target: { value: '{"limit":5}' },
  });
  fireEvent.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(apply).toHaveBeenCalledWith({ limit: 5 });
});

it("字段标签与提示分别关联，状态未知值不伪装成功", async () => {
  const { Field, Status } = await import("./ui");
  render(
    <>
      <Field label="连接名称" hint="只在当前租户内显示">
        <input />
      </Field>
      <Status value="FAILED" />
      <Status value="FUTURE_STATE" />
      <Status value="toString" />
    </>,
  );
  expect(
    screen.getByRole("textbox", { name: "连接名称" }),
  ).toHaveAccessibleDescription("只在当前租户内显示");
  expect(screen.getByText("失败")).toHaveClass("status--danger");
  expect(screen.getByText("FUTURE_STATE")).toHaveClass("status--neutral");
  expect(screen.getByText("toString")).toHaveClass("status--neutral");
});
it("原始证据初始不序列化，展开后保留完整数据", async () => {
  const { JsonDetails } = await import("./ui");
  const serialize = vi.fn(() => ({ evidence: "完整证据" }));
  render(<JsonDetails value={{ toJSON: serialize }} />);
  expect(serialize).not.toHaveBeenCalled();
  const trigger = screen.getByRole("button", { name: "查看原始数据" });
  expect(document.querySelector("details, summary")).toBeNull();
  fireEvent.click(trigger);
  expect(await screen.findByText(/完整证据/)).toBeVisible();
  expect(serialize).toHaveBeenCalledOnce();
  fireEvent.click(trigger);
  expect(screen.queryByText(/完整证据/)).not.toBeInTheDocument();
  expect(serialize).toHaveBeenCalledOnce();
  fireEvent.click(trigger);
  expect(await screen.findByText(/完整证据/)).toBeVisible();
  expect(serialize).toHaveBeenCalledTimes(2);
});
