/** 写入响应未知、CAS冲突与成功重读失败保持不同恢复语义。 */
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, screen } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import userEvent from "@testing-library/user-event";
import { ManagedForm } from "./ManagedForm";
import { ApiError } from "../../api/client";
import { Input } from "../../components/ui";
afterEach(cleanup);
it("网络结果未知后核验只GET，不重发写入", async () => {
  const write = vi.fn().mockRejectedValue(new TypeError("network failed"));
  const read = vi.fn().mockResolvedValue(undefined);
  render(
    <ManagedForm action={write} verify={read}>
      <Input aria-label="草稿" defaultValue="保留内容" />
    </ManagedForm>,
  );
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "保存修改" }));
  expect(
    await screen.findByText("写入结果尚未确认；请核验，不要重复提交。"),
  ).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "核验最新状态" }));
  expect(write).toHaveBeenCalledOnce();
  expect(read).toHaveBeenCalledOnce();
  expect(screen.getByLabelText("草稿")).toHaveValue("保留内容");
  expect(screen.getByRole("button", { name: "保存修改" })).toBeDisabled();
});
it("CAS冲突保留草稿并允许显式修正后重试", async () => {
  const write = vi
    .fn()
    .mockRejectedValue(new ApiError(409, "REVISION_CONFLICT", "修订已变化"));
  render(
    <ManagedForm action={write} verify={async () => {}}>
      <Input aria-label="草稿" defaultValue="未提交内容" />
    </ManagedForm>,
  );
  await userEvent
    .setup()
    .click(screen.getByRole("button", { name: "保存修改" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "REVISION_CONFLICT",
  );
  expect(screen.getByLabelText("草稿")).toHaveValue("未提交内容");
  expect(screen.getByRole("button", { name: "保存修改" })).toBeEnabled();
});
it("写入成功但重读失败，后续核验仍然只有一次写入", async () => {
  const write = vi.fn().mockResolvedValue(undefined);
  const read = vi
    .fn()
    .mockRejectedValueOnce(new Error("读取失败"))
    .mockResolvedValue(undefined);
  render(
    <ManagedForm action={write} verify={read}>
      <p>对象 r2</p>
    </ManagedForm>,
  );
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "保存修改" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("写入已发送");
  await user.click(screen.getByRole("button", { name: "核验最新状态" }));
  expect(write).toHaveBeenCalledOnce();
  expect(read).toHaveBeenCalledTimes(2);
});

it("工作区提交期间禁止放弃，操作在字段外且不创建第二个提交入口", async () => {
  let complete = () => {};
  const result = new Promise<void>((resolve) => {
    complete = resolve;
  });
  const discard = vi.fn();
  render(
    <ManagedForm
      layout="workspace"
      action={() => result}
      verify={async () => {}}
      discard={{ hasChanges: true, onRequest: discard }}
    >
      <Input aria-label="草稿" defaultValue="待提交" />
    </ManagedForm>,
  );
  const user = userEvent.setup();
  const save = screen.getByRole("button", { name: "保存修改" });
  const abandon = screen.getByRole("button", { name: "放弃本地修改" });
  expect(save.closest("fieldset")).toBeNull();
  expect(screen.getAllByRole("button", { name: "保存修改" })).toHaveLength(1);
  await user.click(save);
  expect(abandon).toBeDisabled();
  await user.click(abandon);
  expect(discard).not.toHaveBeenCalled();
  complete();
  await screen.findByText("写入已提交。");
  expect(abandon).toBeDisabled();
  await user.click(abandon);
  expect(discard).not.toHaveBeenCalled();
});

it.each(["submitted", "unknown"])(
  "清空不能绕过pending和%s写入防重状态",
  async (phase) => {
    let finish = () => {};
    let fail: (error: Error) => void = () => {};
    const response = new Promise<void>((resolve, reject) => {
      finish = resolve;
      fail = reject;
    });
    const write = vi.fn(() => response);
    const read = vi.fn().mockResolvedValue(undefined);
    const clear = vi.fn();
    render(
      <ManagedForm
        action={write}
        verify={read}
        clearInput={{ hasInput: true, onClear: clear }}
      >
        <Input aria-label="待颁发名称" defaultValue="draft" />
      </ManagedForm>,
    );
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "保存修改" }));
    const clearButton = screen.getByRole("button", { name: "清空输入" });
    expect(clearButton).toBeDisabled();
    await user.click(clearButton);
    if (phase === "unknown") fail(new TypeError("network failed"));
    else finish();
    await screen.findByText(
      phase === "unknown"
        ? "写入结果尚未确认；请核验，不要重复提交。"
        : "写入已提交。",
    );
    expect(clearButton).toBeDisabled();
    await user.click(clearButton);
    await user.click(screen.getByRole("button", { name: "保存修改" }));
    await user.click(screen.getByRole("button", { name: "核验最新状态" }));
    expect(clear).not.toHaveBeenCalled();
    expect(write).toHaveBeenCalledOnce();
    expect(screen.getByLabelText("待颁发名称")).toHaveValue("draft");
    expect(clearButton).toBeDisabled();
  },
);
