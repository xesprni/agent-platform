/** 请求错误脱离业务布局，并保留去重、重试、失活与独立宿主的可观察性。 */
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Feedback, Loading } from "./feedback";
import { ToastProvider } from "./Toast";
import { OverlayActivityScope } from "./overlay/ModalSurface";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it("无Provider的请求错误仍以浮动提示呈现，重试不占原页面位置", () => {
  const retry = vi.fn();
  const view = render(
    <section>
      <h2>结果投递</h2>
      <Loading loading={false} error="网络暂不可用" retry={retry} />
    </section>,
  );
  expect(view.container).not.toHaveTextContent("网络暂不可用");
  const alert = screen.getByRole("alert");
  expect(alert.closest(".toast-viewport")).not.toBeNull();
  expect(alert).toHaveTextContent("网络暂不可用");
  fireEvent.click(screen.getByRole("button", { name: "重试" }));
  expect(retry).toHaveBeenCalledOnce();
  view.rerender(
    <section>
      <h2>结果投递</h2>
      <Loading loading={false} />
    </section>,
  );
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("同一错误源去重且不会按成功提示的三秒自动消失", () => {
  vi.useFakeTimers();
  const content = (error: string) => (
    <ToastProvider>
      <Feedback error={error} />
    </ToastProvider>
  );
  const view = render(content("状态核验失败，请先重读"));
  view.rerender(content("状态核验失败，请先重读"));
  expect(screen.getAllByRole("alert")).toHaveLength(1);
  act(() => vi.advanceTimersByTime(60_000));
  expect(screen.getByRole("alert")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "关闭提示" }));
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("视图失活或错误源卸载立即撤销错误与旧重试动作", () => {
  const retry = vi.fn();
  const content = (active: boolean) => (
    <ToastProvider>
      <OverlayActivityScope active={active}>
        <Loading loading={false} error="读取失败" retry={retry} />
      </OverlayActivityScope>
    </ToastProvider>
  );
  const view = render(content(true));
  expect(screen.getByRole("alert")).toBeVisible();
  view.rerender(content(false));
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  view.rerender(content(true));
  expect(screen.getByRole("button", { name: "重试" })).toBeVisible();
  view.unmount();
  expect(
    screen.queryByRole("button", { name: "重试" }),
  ).not.toBeInTheDocument();
});

it("字段/JSON业务校验可显式留在输入附近", () => {
  const view = render(<Feedback error="JSON字段类型错误" placement="inline" />);
  expect(view.container).toHaveTextContent("JSON字段类型错误");
  expect(screen.getByRole("alert").closest(".toast-viewport")).toBeNull();
});
