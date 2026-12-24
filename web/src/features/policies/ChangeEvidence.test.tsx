/** 验证证据页签不会串用结果，Agent 刷新前的本地修改可显式保留或放弃。 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { act,
  cleanup,
  fireEvent,
  screen,
  waitFor,
  within } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import { MemoryRouter } from "react-router-dom";
import { ChangeEditor } from "./ChangeEditor";
import { emptyBundle, policyApi } from "./api";
import type { Change, PolicyBundle } from "../../api/contracts";
import { ApiError } from "../../api/client";

const permissions = vi.hoisted(() => ({ execute: true, dataRead: true }));
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    can: (permission: string) =>
      (permission !== "execute" || permissions.execute) &&
      (permission !== "data.read" || permissions.dataRead),
  }),
}));
vi.mock("./PolicyCanvas", () => ({
  default: ({
    bundle,
    onChange,
    disabled,
  }: {
    bundle: PolicyBundle;
    disabled: boolean;
    onChange: (value: PolicyBundle) => void;
  }) => (
    <button
      disabled={disabled}
      onClick={() => onChange({ ...bundle, output_schema: { type: "object" } })}
    >
      修改画布
    </button>
  ),
}));
vi.mock("./RuleSetEditor", () => ({ default: () => null }));
const change: Change = {
  id: "draft-a",
  policy_id: "policy-a",
  revision: 2,
  base_version: 1,
  status: "DRAFT",
  bundle: emptyBundle(),
};

it("兜底保存被输出约束拒绝时保留编辑内容，切完整配置仍保留已应用值", async () => {
  const save = vi
    .spyOn(policyApi, "save")
    .mockRejectedValue(
      new ApiError(
        400,
        "INVALID_FALLBACK",
        "兜底结果不符合输出约束：decision 必须为字符串",
      ),
    );
  render(
    <MemoryRouter>
      <ChangeEditor change={change} reload={vi.fn()} />
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByRole("button", { name: "结果输出" }));
  fireEvent.click(screen.getByRole("switch", { name: "配置执行兜底" }));
  const editor = screen.getByLabelText("固定兜底字段 JSON");
  fireEvent.change(editor, { target: { value: '{"decision":3}' } });
  expect(screen.getByRole("button", { name: "保存草稿" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "应用本地配置" }));
  fireEvent.click(screen.getByRole("button", { name: "保存草稿" }));
  await screen.findByText("兜底结果不符合输出约束：decision 必须为字符串");
  expect(editor).toHaveValue(JSON.stringify({ decision: 3 }, null, 2));
  expect(editor).toBeEnabled();
  expect(save).toHaveBeenCalledWith(
    "draft-a",
    2,
    expect.objectContaining({ fallback: { result: { decision: 3 } } }),
  );
  fireEvent.click(screen.getByRole("button", { name: "完整配置" }));
  expect(screen.getByLabelText("完整策略包（schema_version=2）")).toHaveValue(
    JSON.stringify(
      { ...change.bundle, fallback: { result: { decision: 3 } } },
      null,
      2,
    ),
  );
  fireEvent.click(screen.getByRole("button", { name: "结果输出" }));
  expect(screen.getByLabelText("固定兜底字段 JSON")).toHaveValue(
    JSON.stringify({ decision: 3 }, null, 2),
  );
});

it("失败模拟展示有效兜底但保持失败状态、错误和固定运行链接", async () => {
  vi.spyOn(policyApi, "action").mockResolvedValue({
    run_id: "fallback-simulation",
    status: "FAILED",
    result: null,
    fallback_result: { decision: "REVIEW" },
    effective_result: { decision: "REVIEW" },
    result_source: "FALLBACK",
    error: { code: "EXECUTION_ERROR" },
    trace: [],
  });
  render(
    <MemoryRouter>
      <ChangeEditor change={change} reload={vi.fn()} />
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByRole("button", { name: "模拟与 trace" }));
  fireEvent.change(screen.getByLabelText("业务 ID"), {
    target: { value: "fallback-order" },
  });
  fireEvent.click(screen.getByRole("button", { name: "运行模拟" }));
  expect(await screen.findByText("使用兜底结果")).toBeInTheDocument();
  expect(screen.getByText("失败")).toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent("EXECUTION_ERROR");
  expect(screen.getByRole("link", { name: "查看运行与回放" })).toHaveAttribute(
    "href",
    "/runs/fallback-simulation",
  );
});
afterEach(() => {
  permissions.execute = true;
  permissions.dataRead = true;
  cleanup();
  vi.restoreAllMocks();
});

describe("草稿证据与本地修改", () => {
  it("模拟和差异独立保留，运行链接指向固定模拟记录", async () => {
    vi.spyOn(policyApi, "action").mockResolvedValue({
      run_id: "simulation-a",
      result: { decision: "REVIEW" },
      trace: [],
      bundle_digest: "digest-a",
    });
    vi.spyOn(policyApi, "diff").mockResolvedValue({
      revision: 2,
      base_version: 1,
      diff: "--- base\n+++ candidate\n-old\n+new",
    });
    render(
      <MemoryRouter>
        <ChangeEditor change={change} reload={vi.fn()} />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole("button", { name: "模拟与 trace" }));
    fireEvent.change(screen.getByLabelText("业务 ID"), {
      target: { value: "simulation-order-001" },
    });
    fireEvent.click(screen.getByRole("button", { name: "运行模拟" }));
    expect(
      await screen.findByRole("link", { name: "查看运行与回放" }),
    ).toHaveAttribute("href", "/runs/simulation-a");
    fireEvent.click(screen.getByRole("button", { name: "变更差异" }));
    expect(screen.getByText("尚未加载差异")).toBeInTheDocument();
    expect(screen.queryByText("simulation-a")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "获取服务端差异" }));
    expect(
      await screen.findByLabelText("文本差异：加号为新增，减号为删除"),
    ).toHaveTextContent("+new");
    fireEvent.click(screen.getByRole("button", { name: "模拟与 trace" }));
    expect(
      screen.getByRole("link", { name: "查看运行与回放" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByLabelText("文本差异：加号为新增，减号为删除"),
    ).not.toBeInTheDocument();
  });

  it("报告本地修改，取消放弃保留修改，确认放弃恢复原草稿且不发写请求", async () => {
    const onDirtyChange = vi.fn();
    const save = vi.spyOn(policyApi, "save");
    render(
      <MemoryRouter>
        <ChangeEditor
          change={change}
          reload={vi.fn()}
          onDirtyChange={onDirtyChange}
        />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "修改画布" }));
    await waitFor(() => expect(onDirtyChange).toHaveBeenLastCalledWith(true));
    fireEvent.click(screen.getByRole("button", { name: "放弃本地修改" }));
    fireEvent.click(
      within(screen.getByRole("alertdialog")).getByRole("button", {
        name: "取消",
      }),
    );
    expect(screen.getByText("尚未保存")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "放弃本地修改" }));
    fireEvent.click(
      within(screen.getByRole("alertdialog")).getByRole("button", {
        name: "确认放弃",
      }),
    );
    await waitFor(() => expect(onDirtyChange).toHaveBeenLastCalledWith(false));
    expect(screen.queryByText("尚未保存")).not.toBeInTheDocument();
    expect(save).not.toHaveBeenCalled();
  });
});

it("保存等待期间锁定草稿，并保留提交时的固定内容", async () => {
  let finishSave: () => void = () => {
    throw new Error("保存尚未开始");
  };
  const save = vi.spyOn(policyApi, "save").mockImplementation(async () => {
    await new Promise<void>((resolve) => {
      finishSave = resolve;
    });
    return change;
  });
  const reload = vi.fn();
  render(
    <MemoryRouter>
      <ChangeEditor change={change} reload={reload} />
    </MemoryRouter>,
  );
  fireEvent.click(await screen.findByRole("button", { name: "修改画布" }));
  fireEvent.click(screen.getByRole("button", { name: "保存草稿" }));
  expect(screen.getByRole("button", { name: "修改画布" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "放弃本地修改" })).toBeDisabled();
  expect(save).toHaveBeenCalledWith(
    change.id,
    change.revision,
    expect.objectContaining({ output_schema: { type: "object" } }),
  );
  fireEvent.click(screen.getByRole("button", { name: "完整配置" }));
  expect(screen.getByRole("button", { name: "应用本地配置" })).toBeDisabled();
  await act(async () => finishSave());
  expect(reload).toHaveBeenCalledTimes(1);
});

it("权威重读锁定编辑", async () => {
  render(
    <MemoryRouter>
      <ChangeEditor change={change} reload={vi.fn()} refreshing />
    </MemoryRouter>,
  );
  expect(
    await screen.findByRole("button", { name: "修改画布" }),
  ).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "模拟与 trace" }));
  expect(screen.getByRole("button", { name: "运行模拟" })).toBeDisabled();
});

it.each(["execute", "data.read"])(
  "缺少 %s 权限不能发起模拟",
  async (permission) => {
    permissions.execute = permission !== "execute";
    permissions.dataRead = permission !== "data.read";
    const action = vi.spyOn(policyApi, "action");
    render(
      <MemoryRouter>
        <ChangeEditor change={change} reload={vi.fn()} />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole("button", { name: "模拟与 trace" }));
    const simulate = screen.getByRole("button", { name: "运行模拟" });
    expect(simulate).toBeDisabled();
    fireEvent.click(simulate);
    expect(action).not.toHaveBeenCalled();
  },
);

it("模拟必须填写独立业务 ID，错误保留输入且不发请求", async () => {
  const action = vi.spyOn(policyApi, "action").mockResolvedValue({
    run_id: "business-simulation",
    result: {},
    trace: [],
  });
  render(
    <MemoryRouter>
      <ChangeEditor change={change} reload={vi.fn()} />
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByRole("button", { name: "模拟与 trace" }));
  fireEvent.click(screen.getByRole("button", { name: "运行模拟" }));
  expect(await screen.findByText("请填写业务 ID。")).toBeVisible();
  expect(action).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("业务 ID"), {
    target: { value: "simulation-Order-0001" },
  });
  fireEvent.click(screen.getByRole("button", { name: "运行模拟" }));
  await waitFor(() =>
    expect(action).toHaveBeenCalledWith(change.id, "simulate", {
      expected_revision: change.revision,
      business_id: "simulation-Order-0001",
      inputs: {},
    }),
  );
});
