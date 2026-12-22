/** 停止由服务端接受；请求防重、停写等待及迟到响应均不能释放另一会话。 */
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ToastProvider } from "../../components/ui";
import { AgentRunStop } from "./AgentRunStop";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("一次点击直接取消，受理后保持停止中直到父级确认停写", async () => {
  let release: (value: Response) => void = () => {};
  const pending = new Promise<Response>((resolve) => {
    release = resolve;
  });
  const fetcher = vi.fn(() => pending);
  vi.stubGlobal("fetch", fetcher);
  const onRequested = vi.fn();
  render(
    <ToastProvider>
      <AgentRunStop
        runId="run-a"
        cancellable
        stopping={false}
        onRequested={onRequested}
      />
    </ToastProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "停止" }));
  fireEvent.click(screen.getByRole("button", { name: "停止中…" }));
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(fetcher).toHaveBeenCalledWith(
    "/admin/riskcenter/agent-runs/run-a/cancel",
    expect.objectContaining({ method: "POST" }),
  );
  release(Response.json({ id: "run-a", status: "CANCELLED" }));
  await waitFor(() => expect(onRequested).toHaveBeenCalledTimes(1));
  expect(screen.getByRole("button", { name: "停止中…" })).toBeDisabled();
});

it("取消失败可显式重试，旧会话的迟到响应不触发新会话刷新", async () => {
  let release: (value: Response) => void = () => {};
  const late = new Promise<Response>((resolve) => {
    release = resolve;
  });
  const fetcher = vi
    .fn()
    .mockRejectedValueOnce(new Error("网络中断"))
    .mockReturnValueOnce(late);
  vi.stubGlobal("fetch", fetcher);
  const first = vi.fn();
  const second = vi.fn();
  const view = render(
    <ToastProvider>
      <AgentRunStop
        key="a"
        runId="a"
        cancellable
        stopping={false}
        onRequested={first}
      />
    </ToastProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "停止" }));
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "停止" })).toBeEnabled(),
  );
  fireEvent.click(screen.getByRole("button", { name: "停止" }));
  expect(fetcher).toHaveBeenCalledTimes(2);
  view.rerender(
    <ToastProvider>
      <AgentRunStop
        key="b"
        runId="b"
        cancellable
        stopping={false}
        onRequested={second}
      />
    </ToastProvider>,
  );
  release(Response.json({ id: "a", status: "CANCELLED" }));
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "停止" })).toBeEnabled(),
  );
  expect(first).not.toHaveBeenCalled();
  expect(second).not.toHaveBeenCalled();
});
