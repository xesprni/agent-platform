/** 删除以合成回执验证确认、CAS上下文和未知结果恢复；不操作真实目录。 */
import { afterEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { ApiError } from "../../api/client";
import { ToastProvider } from "../../components/ui";
import {
  ResourceDeleteAction,
  type DeletionReceipt,
} from "./ResourceDeleteAction";

const identity = vi.hoisted(() => ({ id: "operator" }));
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: identity.id, tenant_id: "tenant" } }),
}));
let sequence = 0;
function setup() {
  const target = { id: `asset-${++sequence}`, name: "风控模型", version: "r7" };
  const receipt = { id: target.id, deleted_at: "2026-10-27T11:00:00Z" };
  const remove = vi.fn<(reason: string) => Promise<DeletionReceipt>>(
    async () => receipt,
  );
  const read = vi.fn(async (): Promise<DeletionReceipt> => receipt);
  const reload = vi.fn(async () => undefined);
  const props = {
    kind: "model",
    label: "模型连接",
    target,
    allowed: true,
    remove,
    read,
    reload,
  };
  const view = render(
    <ToastProvider>
      <ResourceDeleteAction {...props} />
    </ToastProvider>,
  );
  const open = () =>
    fireEvent.click(
      screen.getByRole("button", { name: "删除模型连接 风控模型" }),
    );
  const reason = () =>
    fireEvent.change(screen.getByLabelText("删除原因"), {
      target: { value: "  已确认不再使用  " },
    });
  return {
    ...view,
    props,
    target,
    receipt,
    remove,
    read,
    reload,
    open,
    reason,
  };
}
afterEach(() => {
  cleanup();
  identity.id = "operator";
});

it("打开只确认所见对象与版本，原因就地校验，取消零写入", () => {
  const state = setup();
  state.open();
  expect(screen.getByRole("alertdialog")).toHaveTextContent("风控模型");
  expect(screen.getByRole("alertdialog")).toHaveTextContent("r7");
  expect(screen.getByRole("button", { name: "确认删除" })).toBeDisabled();
  fireEvent.change(screen.getByLabelText("删除原因"), {
    target: { value: "太短" },
  });
  expect(screen.getByLabelText("删除原因")).toHaveAttribute(
    "aria-invalid",
    "true",
  );
  expect(screen.getByLabelText("删除原因")).toHaveAccessibleDescription(
    /至少5个字/,
  );
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  expect(state.remove).not.toHaveBeenCalled();
  expect(state.read).not.toHaveBeenCalled();
  expect(state.reload).not.toHaveBeenCalled();
});

it("同步双击仅发送一次删除，在途不能取消，回执匹配后重读目录", async () => {
  const state = setup();
  let resolve: ((value: DeletionReceipt) => void) | undefined;
  state.remove.mockImplementation(
    () =>
      new Promise((done) => {
        resolve = done;
      }),
  );
  state.open();
  state.reason();
  const confirm = screen.getByRole("button", { name: "确认删除" });
  fireEvent.click(confirm);
  fireEvent.click(confirm);
  expect(state.remove).toHaveBeenCalledExactlyOnceWith("已确认不再使用");
  expect(screen.getByRole("button", { name: "取消" })).toBeDisabled();
  await act(async () => resolve?.(state.receipt));
  await waitFor(() =>
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
  );
  expect(state.reload).toHaveBeenCalledTimes(1);
  expect(state.read).not.toHaveBeenCalled();
});

it("网络未知跨关闭和组件重挂保留；核验未删事实不能刷新或再次DELETE", async () => {
  const state = setup();
  state.remove.mockRejectedValueOnce(new TypeError("连接中断"));
  state.read.mockResolvedValueOnce({ id: state.target.id, deleted_at: null });
  state.open();
  state.reason();
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "删除结果尚未确认",
  );
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  state.unmount();
  render(
    <ToastProvider>
      <ResourceDeleteAction {...state.props} />
    </ToastProvider>,
  );
  state.open();
  expect(screen.getByLabelText("删除原因")).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "核验删除状态" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "未确认目标已删除",
  );
  expect(state.reload).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "核验删除状态" }));
  await waitFor(() =>
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
  );
  expect(state.remove).toHaveBeenCalledTimes(1);
  expect(state.read).toHaveBeenCalledTimes(2);
  expect(state.reload).toHaveBeenCalledTimes(1);
});

it("删除成功但目录刷新失败后，再次确认只GET固定详情核验", async () => {
  const state = setup();
  state.reload.mockRejectedValueOnce(new Error("列表暂不可用"));
  state.open();
  state.reason();
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "操作已提交，但状态刷新失败",
  );
  fireEvent.click(screen.getByRole("button", { name: "核验删除状态" }));
  await waitFor(() =>
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
  );
  expect(state.remove).toHaveBeenCalledTimes(1);
  expect(state.read).toHaveBeenCalledTimes(1);
  expect(state.reload).toHaveBeenCalledTimes(2);
});

it.each(["首次成功", "未知后核验"])(
  "%s删除末行时，刷新卸载触发器仍保留单次成功Toast并清理已完成阶段",
  async (phase) => {
    const state = setup();
    state.reload.mockImplementation(async () => {
      state.rerender(
        <ToastProvider>
          <p>当前页已空，目录正在收缩页码</p>
        </ToastProvider>,
      );
    });
    if (phase === "未知后核验")
      state.remove.mockRejectedValueOnce(new TypeError("连接中断"));
    state.open();
    state.reason();
    fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
    if (phase === "未知后核验") {
      expect(await screen.findByRole("alert")).toHaveTextContent(
        "删除结果尚未确认",
      );
      fireEvent.click(screen.getByRole("button", { name: "核验删除状态" }));
    }
    await screen.findByText("当前页已空，目录正在收缩页码");
    await waitFor(() =>
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
    );
    expect(screen.getAllByText("模型连接已删除")).toHaveLength(1);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(state.remove).toHaveBeenCalledTimes(1);
    expect(state.read).toHaveBeenCalledTimes(phase === "未知后核验" ? 1 : 0);
    expect(state.reload).toHaveBeenCalledTimes(1);

    // 同一合成ID重新挂载仅用于观察内部阶段已清理，不模拟生产对象复活或再次删除。
    state.rerender(
      <ToastProvider>
        <ResourceDeleteAction {...state.props} />
      </ToastProvider>,
    );
    state.open();
    expect(screen.getByRole("button", { name: "确认删除" })).toBeDisabled();
    expect(
      screen.queryByRole("button", { name: "核验删除状态" }),
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    expect(state.remove).toHaveBeenCalledTimes(1);
  },
);

it("错误对象或缺少删除时间的成功HTTP回执仍为未知，不宣告删除", async () => {
  const state = setup();
  state.remove.mockResolvedValueOnce({
    id: "other",
    deleted_at: state.receipt.deleted_at,
  });
  state.open();
  state.reason();
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "删除结果尚未确认",
  );
  expect(screen.queryByText("模型连接已删除")).not.toBeInTheDocument();
  expect(state.reload).not.toHaveBeenCalled();
  expect(state.read).not.toHaveBeenCalled();
});

it("4xx确定拒绝保留原因并允许重新确认，不冒充已删除", async () => {
  const state = setup();
  state.remove.mockRejectedValueOnce(
    new ApiError(409, "REVISION_CONFLICT", "修订已变化"),
  );
  state.open();
  state.reason();
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("修订已变化");
  expect(screen.getByLabelText("删除原因")).toHaveValue("  已确认不再使用  ");
  expect(screen.getByLabelText("删除原因")).toBeEnabled();
  expect(screen.getByRole("button", { name: "确认删除" })).toBeEnabled();
  expect(state.reload).not.toHaveBeenCalled();
});

it("身份或CAS变更作废旧确认，迟到回执不能刷新新身份目录", async () => {
  const state = setup();
  let resolve: ((value: DeletionReceipt) => void) | undefined;
  state.remove.mockImplementation(
    () =>
      new Promise((done) => {
        resolve = done;
      }),
  );
  state.open();
  state.reason();
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  identity.id = "other-operator";
  state.rerender(
    <ToastProvider>
      <ResourceDeleteAction {...state.props} />
    </ToastProvider>,
  );
  await waitFor(() =>
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
  );
  await act(async () => resolve?.(state.receipt));
  expect(state.reload).not.toHaveBeenCalled();
  expect(screen.queryByText("模型连接已删除")).not.toBeInTheDocument();
  state.open();
  expect(screen.getByRole("button", { name: "确认删除" })).toBeDisabled();
  state.rerender(
    <ToastProvider>
      <ResourceDeleteAction
        {...state.props}
        target={{ ...state.target, version: "r8" }}
      />
    </ToastProvider>,
  );
  await waitFor(() =>
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
  );
});
