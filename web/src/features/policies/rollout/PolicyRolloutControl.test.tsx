/** 灰度确认绑定精确修订；刷新失败只重读，百分比及真实计数可由用户核对。 */
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { emptyBundle } from "../api";
import { PolicyRolloutControl } from "./PolicyRolloutControl";
import { rolloutApi, type RolloutOverview } from "./api";

const access = vi.hoisted(() => ({ publish: true }));
vi.mock("../../auth/AuthProvider", () => ({
  useAuth: () => ({ can: () => access.publish }),
}));
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  access.publish = true;
});
const props = {
  policy: { id: "p", name: "提现策略", active_version: 4 },
  refreshing: false,
  dirty: false,
  onDirtyChange: () => {},
  reload: async () => {},
  change: {
    id: "c",
    policy_id: "p",
    revision: 2,
    status: "APPROVED",
    base_version: 4,
    bundle: emptyBundle(),
    content_digest: "digest",
    check_report: {
      revision: 2,
      content_digest: "digest",
      base_version: 4,
      requirements_digest: "requirements",
      passed: true,
      checks: [{ name: "compile", required: true, status: "PASSED" }],
      evidence: { fixed_sample_runs: {}, replay_run_ids: [] },
    },
  },
};
const overview: RolloutOverview = {
  revision_id: "r1",
  action: "start",
  stable_version: 4,
  candidate_version: 5,
  basis_points: 125,
  stable: { accepted: 10, failed: 1, timed_out: 0 },
  candidate: { accepted: 2, failed: 0, timed_out: 1 },
};

it("只接受两位精度的百分比，写入后读失败保留同一确认会话", async () => {
  const read = vi
    .spyOn(rolloutApi, "read")
    .mockResolvedValueOnce(null)
    .mockRejectedValueOnce(new Error("暂时无法读取"))
    .mockResolvedValue(overview);
  const start = vi
    .spyOn(rolloutApi, "start")
    .mockResolvedValue({ id: "r1", version: 5 });
  render(<PolicyRolloutControl {...props} />);
  expect(read).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "流量灰度" }));
  fireEvent.click(await screen.findByRole("button", { name: "开始灰度" }));
  const dialog = await screen.findByRole("dialog", { name: "开始灰度" });
  const share = within(dialog).getByLabelText("灰度流量（%）");
  const confirm = within(dialog).getByRole("button", { name: "确认开始灰度" });
  fireEvent.change(share, { target: { value: "0.001" } });
  expect(confirm).toBeDisabled();
  fireEvent.change(share, { target: { value: "1.25" } });
  fireEvent.click(confirm);
  const retry = await within(dialog).findByRole("button", {
    name: "重新读取状态",
  });
  await waitFor(() => expect(retry).toBeEnabled());
  fireEvent.click(retry);
  await waitFor(() =>
    expect(screen.queryByRole("dialog", { name: "开始灰度" })).toBeNull(),
  );
  expect(start).toHaveBeenCalledTimes(1);
  expect(start).toHaveBeenCalledWith("c", {
    expected_revision: 2,
    basis_points: 125,
    idempotency_key: expect.any(String),
  });
  expect(screen.getByRole("table")).toHaveTextContent("1.25%");
});

it.each(["调整比例", "停止灰度", "全量发布"] as const)(
  "用所见回执提交%s并展示对应影响",
  async (label) => {
    vi.spyOn(rolloutApi, "read").mockResolvedValue(overview);
    const update = vi
      .spyOn(rolloutApi, "update")
      .mockResolvedValue({ id: "r2", version: 5 });
    render(<PolicyRolloutControl {...props} />);
    fireEvent.click(screen.getByRole("button", { name: "流量灰度" }));
    fireEvent.click(await screen.findByRole("button", { name: label }));
    const dialog = screen.getByRole("dialog", { name: label });
    const confirm = within(dialog).getByRole("button", {
      name: `确认${label}`,
    });
    expect(confirm).toBeDisabled();
    if (label === "调整比例")
      fireEvent.change(within(dialog).getByLabelText("灰度流量（%）"), {
        target: { value: "75" },
      });
    fireEvent.change(within(dialog).getByLabelText("操作原因"), {
      target: { value: "人工核对完成" },
    });
    fireEvent.click(confirm);
    const action = {
      调整比例: "adjust",
      停止灰度: "stop",
      全量发布: "promote",
    }[label];
    await waitFor(() =>
      expect(update).toHaveBeenCalledWith("p", {
        action,
        reason: "人工核对完成",
        expected_revision_id: "r1",
        idempotency_key: expect.any(String),
        ...(label === "调整比例" ? { basis_points: 7500 } : {}),
      }),
    );
  },
);

it("只读身份可看两组运行统计", async () => {
  access.publish = false;
  vi.spyOn(rolloutApi, "read").mockResolvedValue(overview);
  render(<PolicyRolloutControl {...props} />);
  fireEvent.click(screen.getByRole("button", { name: "流量灰度" }));
  expect(await screen.findByRole("table")).toHaveTextContent("稳定版 v4");
  expect(screen.queryByRole("button", { name: "调整比例" })).toBeNull();
});
