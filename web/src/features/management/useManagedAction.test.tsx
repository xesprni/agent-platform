/** 身份或实例变化后，旧写入响应不能再触发旧对象的核验。 */
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import userEvent from "@testing-library/user-event";
import { api } from "../../api/client";
import { Button } from "../../components/ui";
import { useManagedAction } from "./useManagedAction";

afterEach(() => {
  cleanup();
  api.setToken(null);
});
function Harness({
  write,
  read,
}: {
  write: () => Promise<void>;
  read: () => Promise<void>;
}) {
  const state = useManagedAction();
  return (
    <>
      <Button onClick={() => void state.execute(write, read)}>执行</Button>
      <p>{state.error}</p>
    </>
  );
}

it.each(["unmount", "identity"])(
  "写入期间%s，迟到结果不会触发旧对象读取或重复写入",
  async (change) => {
    let finish = () => {};
    const pending = new Promise<void>((resolve) => {
      finish = resolve;
    });
    const write = vi.fn(() => pending);
    const read = vi.fn().mockResolvedValue(undefined);
    const view = render(<Harness write={write} read={read} />);
    await userEvent.setup().click(screen.getByRole("button", { name: "执行" }));
    if (change === "unmount") view.unmount();
    else api.setToken("synthetic-new-identity");
    await act(async () => {
      finish();
      await pending;
    });
    expect(write).toHaveBeenCalledOnce();
    expect(read).not.toHaveBeenCalled();
  },
);

it("写入后身份已变，不继续旧核验且不声称已撤回写入", async () => {
  const read = vi.fn().mockResolvedValue(undefined);
  const write = vi.fn(async () => {
    api.setToken("synthetic-new-identity");
  });
  render(<Harness write={write} read={read} />);
  await userEvent.setup().click(screen.getByRole("button", { name: "执行" }));
  expect(
    await screen.findByText(/写入已发送.*操作上下文已变化/),
  ).toBeInTheDocument();
  expect(write).toHaveBeenCalledOnce();
  expect(read).not.toHaveBeenCalled();
});
