import { chooseSelect, readSelectedValue } from "../../test-support/select";
/** 核心画布保留，辅助任务有独立取消/错误语义；第三方画布仅隔离渲染。 */
import { useEffect, useState } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import {
  createMemoryRouter,
  RouterProvider,
  MemoryRouter,
} from "react-router-dom";
import type { Change, PolicyBundle } from "../../api/contracts";
import { PolicyDetail } from "./PolicyDetail";
import { ChangeEditor } from "./ChangeEditor";
import { ChangeChecks } from "./ChangeChecks";
import { AdvancedDependencies } from "./AdvancedDependencies";
import {
  PolicyDraftInputs,
  PolicyJsonEditor,
  usePolicyDraftInputs,
} from "./PolicyDraftInputs";
import { ConnectionPicker } from "./editors/ConnectionPicker";
import { PolicyAssistant } from "./PolicyAssistant";
import { defaultConfig } from "../agents/types";
import { emptyBundle, policyApi } from "./api";
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({ can: () => true }),
}));
vi.mock("./jdmSetup", () => ({}));
vi.mock("./PolicyCanvas", () => ({
  default: ({
    bundle,
    onChange,
    disabled,
  }: {
    bundle: PolicyBundle;
    onChange: (value: PolicyBundle) => void;
    disabled: boolean;
  }) => (
    <button
      disabled={disabled}
      onClick={() => onChange({ ...bundle, output_schema: { type: "object" } })}
    >
      测试修改画布
    </button>
  ),
}));
vi.mock("@gorules/jdm-editor", () => ({
  JdmConfigProvider: ({ children }: { children: React.ReactNode }) => (
    <>{children}</>
  ),
  DecisionGraph: () => <div>规则画布</div>,
}));
vi.mock("../agents/AgentChat", () => ({
  AgentChat: ({
    profileId,
    onDirtyChange,
  }: {
    profileId: string;
    onDirtyChange?: (dirty: boolean) => void;
  }) => {
    const [text, setText] = useState("");
    useEffect(() => {
      onDirtyChange?.(Boolean(text));
    }, [text, onDirtyChange]);
    return (
      <>
        <p>会话 {profileId}</p>
        <label>
          协作消息
          <input
            value={text}
            onChange={(event) => setText(event.target.value)}
          />
        </label>
      </>
    );
  },
}));
const candidate: Change = {
  id: "draft-a",
  policy_id: "policy-a",
  revision: 3,
  status: "DRAFT",
  bundle: emptyBundle(),
  base_version: 1,
  content_digest: "digest",
  check_report: {
    revision: 3,
    content_digest: "digest",
    base_version: 1,
    requirements_digest: "requirements",
    passed: true,
    checks: [{ name: "compile", required: true, status: "PASSED" }],
    evidence: { fixed_sample_runs: {}, replay_run_ids: [] },
  },
};
const policy = {
  id: "policy-a",
  name: "授信策略",
  scenario: "credit",
  active_version: 1,
};
beforeEach(() => {
  vi.spyOn(policyApi, "detail").mockResolvedValue(policy);
  vi.spyOn(policyApi, "changes").mockResolvedValue({
    items: [candidate],
    total: 1,
  });
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => Response.json({ items: [], total: 0 })),
  );
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
function detail() {
  const router = createMemoryRouter(
    [{ path: "/policies/:id", element: <PolicyDetail /> }],
    { initialEntries: ["/policies/policy-a"] },
  );
  render(<RouterProvider router={router} />);
  return router;
}
it("已删策略深链保留发布版本和审计阅读，不加载可编辑候选", async () => {
  vi.mocked(policyApi.detail).mockResolvedValue({
    ...policy,
    deleted_at: "2026-10-27T11:00:00Z",
  });
  detail();
  await screen.findByRole("heading", { name: "授信策略" });
  expect(screen.getByText(/策略已删除/)).toBeVisible();
  expect(policyApi.changes).not.toHaveBeenCalled();
  expect(
    screen.queryByRole("button", { name: "创建新草稿" }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "测试修改画布" }),
  ).not.toBeInTheDocument();
  await screen.findByRole("table", { name: "策略发布版本" });
  fireEvent.click(screen.getByRole("button", { name: "查看发布与回滚记录" }));
  await waitFor(() =>
    expect(
      vi
        .mocked(fetch)
        .mock.calls.some(([url]) =>
          String(url).includes("/audits?resource_id=policy-a"),
        ),
    ).toBe(true),
  );
  expect(
    vi
      .mocked(fetch)
      .mock.calls.every(
        ([, options]) => !options?.method || options.method === "GET",
      ),
  ).toBe(true);
});
it("首屏不读历史；创建草稿展示来源/基线，成功读取失败只重读并定位新候选", async () => {
  const next = { ...candidate, id: "draft-new", revision: 1 };
  const create = vi.spyOn(policyApi, "createChange").mockResolvedValue(next);
  vi.mocked(policyApi.changes)
    .mockResolvedValueOnce({ items: [candidate], total: 1 })
    .mockRejectedValueOnce(new Error("读取暂失败"))
    .mockResolvedValue({ items: [next, candidate], total: 2 });
  detail();
  await screen.findByRole("button", { name: "创建新草稿" });
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "创建新草稿" }));
  let dialog = screen.getByRole("alertdialog");
  expect(dialog).toHaveTextContent("draft-a · r3");
  expect(dialog).toHaveTextContent("基线版本");
  fireEvent.click(within(dialog).getByRole("button", { name: "取消" }));
  expect(create).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "创建新草稿" }));
  dialog = screen.getByRole("alertdialog");
  fireEvent.click(within(dialog).getByRole("button", { name: "确认创建草稿" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent(
    "操作已提交",
  );
  expect(create).toHaveBeenCalledWith("policy-a", candidate.bundle, 1);
  fireEvent.click(within(dialog).getByRole("button", { name: "确认创建草稿" }));
  await waitFor(() =>
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
  );
  expect(create).toHaveBeenCalledTimes(1);
  expect(readSelectedValue("变更草稿")).toBe("draft-new");
});
it("未应用完整 JSON 的切模式取消保稿；确认切换不提交", async () => {
  const dirty = vi.fn();
  const save = vi.spyOn(policyApi, "save");
  render(
    <MemoryRouter>
      <ChangeEditor change={candidate} reload={vi.fn()} onDirtyChange={dirty} />
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByRole("button", { name: "完整配置" }));
  const raw = screen.getByRole("textbox", { name: /完整策略包/ });
  fireEvent.change(raw, { target: { value: "{not-applied" } });
  await waitFor(() => expect(dirty).toHaveBeenLastCalledWith(true));
  fireEvent.click(screen.getByRole("button", { name: "变更差异" }));
  fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(raw).toHaveValue("{not-applied");
  fireEvent.click(screen.getByRole("button", { name: "变更差异" }));
  fireEvent.click(screen.getByRole("button", { name: "放弃输入并切换" }));
  expect(await screen.findByText("尚未加载差异")).toBeInTheDocument();
  expect(save).not.toHaveBeenCalled();
});
it("固定连接选择取消不写父包，只有明确应用才固定真实修订", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({
        items: [
          {
            id: "conn",
            name: "画像",
            revision: 4,
            kind: "http",
            config: defaultConfig(),
            secret_ref: "ref",
            enabled: true,
          },
        ],
        total: 1,
      }),
    ),
  );
  const changed = vi.fn();
  render(
    <PolicyDraftInputs>
      <ConnectionPicker
        bundle={emptyBundle()}
        selected=""
        disabled={false}
        onChange={changed}
      />
    </PolicyDraftInputs>,
  );
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(
    screen.getByRole("button", { name: "从登记连接添加固定快照" }),
  );
  await chooseSelect("登记连接当前修订", "画像 · http r4");
  expect(changed).not.toHaveBeenCalled();
  fireEvent.click(
    within(screen.getByRole("dialog")).getByRole("button", { name: "取消" }),
  );
  fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(readSelectedValue("登记连接当前修订")).toBe("conn");
  fireEvent.click(screen.getByRole("button", { name: "应用固定修订" }));
  expect(changed).toHaveBeenCalledWith(
    expect.objectContaining({
      connections: {
        "conn@r4": {
          id: "conn",
          revision: 4,
          kind: "http",
          config: defaultConfig(),
          secret_ref: "ref",
        },
      },
    }),
    "conn@r4",
  );
});
it("高级依赖未应用 JSON 关闭有保护，取消关闭保留原始文本", async () => {
  const apply = vi.fn();
  const close = vi.fn();
  render(
    <PolicyDraftInputs>
      <AdvancedDependencies
        bundle={emptyBundle()}
        onApply={apply}
        onClose={close}
      />
    </PolicyDraftInputs>,
  );
  fireEvent.change(screen.getByLabelText("operations"), {
    target: { value: "{invalid" },
  });
  fireEvent.click(
    within(screen.getByRole("dialog")).getByRole("button", { name: "取消" }),
  );
  fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(screen.getByLabelText("operations")).toHaveValue("{invalid");
  expect(screen.getByRole("button", { name: "应用到策略草稿" })).toBeDisabled();
  expect(apply).not.toHaveBeenCalled();
  expect(close).not.toHaveBeenCalled();
});
it("送审有修订/门禁确认；拒绝原因失败保稿且成功刷新失败只重读", async () => {
  const action = vi.spyOn(policyApi, "action").mockResolvedValue({});
  const reload = vi.fn().mockResolvedValue(undefined);
  const view = render(
    <MemoryRouter>
      <ChangeEditor change={candidate} reload={reload} />
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByRole("button", { name: "提交审核" }));
  expect(screen.getByRole("alertdialog")).toHaveTextContent("当前修订通过");
  fireEvent.click(screen.getByRole("button", { name: "确认提交审核" }));
  await waitFor(() =>
    expect(action).toHaveBeenCalledWith("draft-a", "submit-review", {
      expected_revision: 3,
    }),
  );
  view.rerender(
    <MemoryRouter>
      <ChangeEditor
        change={{ ...candidate, status: "IN_REVIEW" }}
        reload={reload}
      />
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByRole("button", { name: "拒绝当前审核" }));
  fireEvent.change(screen.getByLabelText("拒绝原因"), {
    target: { value: "需要核对固定样例" },
  });
  action.mockRejectedValueOnce(new Error("CAS 冲突"));
  fireEvent.click(screen.getByRole("button", { name: "拒绝并退回草稿" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("CAS 冲突");
  expect(screen.getByLabelText("拒绝原因")).toHaveValue("需要核对固定样例");
  reload.mockRejectedValueOnce(new Error("读取失败"));
  fireEvent.click(screen.getByRole("button", { name: "拒绝并退回草稿" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("操作已提交");
  const calls = action.mock.calls.length;
  fireEvent.click(screen.getByRole("button", { name: "重新读取状态" }));
  await waitFor(() =>
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
  );
  expect(action).toHaveBeenCalledTimes(calls);
});
it("拒绝审核的权威刷新期间保留同次会话，读取失败后只重读", async () => {
  const review = { ...candidate, status: "IN_REVIEW" };
  let failReload!: (error: Error) => void;
  vi.mocked(policyApi.changes)
    .mockResolvedValueOnce({ items: [review], total: 1 })
    .mockImplementationOnce(
      () => new Promise((_, reject) => (failReload = reject)),
    )
    .mockResolvedValue({
      items: [{ ...candidate, revision: 4 }],
      total: 1,
    });
  const action = vi.spyOn(policyApi, "action").mockResolvedValue({});
  detail();
  fireEvent.click(await screen.findByRole("button", { name: "拒绝当前审核" }));
  fireEvent.change(screen.getByLabelText("拒绝原因"), {
    target: { value: "需要核对固定样例" },
  });
  fireEvent.click(screen.getByRole("button", { name: "拒绝并退回草稿" }));
  await waitFor(() => expect(failReload).toBeDefined());
  expect(screen.getByLabelText("拒绝原因")).toHaveValue("需要核对固定样例");
  expect(screen.getByRole("button", { name: "重新读取状态" })).toBeDisabled();
  failReload(new Error("读取暂失败"));
  expect(await screen.findAllByRole("alert")).toEqual(
    expect.arrayContaining([
      expect.objectContaining({
        textContent: expect.stringContaining("操作已提交"),
      }),
    ]),
  );
  expect(screen.getByLabelText("拒绝原因")).toHaveValue("需要核对固定样例");
  fireEvent.click(screen.getByRole("button", { name: "重新读取状态" }));
  await waitFor(() =>
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
  );
  expect(action).toHaveBeenCalledTimes(1);
  expect(action).toHaveBeenCalledWith("draft-a", "reject", {
    expected_revision: 3,
    reason: "需要核对固定样例",
  });
});
it("检查证据按需补充；本地证据不阻断自身编辑，失败保留输入", async () => {
  const action = vi
    .spyOn(policyApi, "action")
    .mockRejectedValueOnce(new Error("证据无效"));
  const reload = vi.fn();
  render(
    <MemoryRouter>
      <PolicyDraftInputs>
        <ChangeChecks change={candidate} disabled={false} reload={reload} />
      </PolicyDraftInputs>
    </MemoryRouter>,
  );
  expect(
    screen.queryByLabelText("历史回放 run_id（逗号分隔）"),
  ).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "补充 / 校验证据" }));
  fireEvent.change(screen.getByLabelText("历史回放 run_id（逗号分隔）"), {
    target: { value: "replay-a" },
  });
  fireEvent.click(screen.getByRole("button", { name: "执行完整门禁校验" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("证据无效");
  expect(screen.getByLabelText("历史回放 run_id（逗号分隔）")).toHaveValue(
    "replay-a",
  );
  expect(action).toHaveBeenCalledWith("draft-a", "check", {
    expected_revision: 3,
    fixed_sample_runs: {},
    replay_run_ids: ["replay-a"],
  });
});
it("样例证据拒绝非字符串映射，普通字段变化仍保留原文，修正后才允许校验", async () => {
  const action = vi.spyOn(policyApi, "action").mockResolvedValue({});
  render(
    <MemoryRouter>
      <PolicyDraftInputs>
        <ChangeChecks change={candidate} disabled={false} reload={vi.fn()} />
      </PolicyDraftInputs>
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByRole("button", { name: "补充 / 校验证据" }));
  const raw = screen.getByRole("textbox", {
    name: "固定样例证据（sample_id → simulation_run_id）",
  });
  fireEvent.change(raw, { target: { value: '{"sample": 1}' } });
  fireEvent.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "证据须为 sample_id 到 simulation_run_id 字符串的映射。",
  );
  expect(raw).toHaveValue('{"sample": 1}');
  expect(raw).toHaveAttribute("aria-invalid", "true");
  fireEvent.change(screen.getByLabelText("历史回放 run_id（逗号分隔）"), {
    target: { value: "replay-a" },
  });
  expect(raw).toHaveValue('{"sample": 1}');
  expect(
    screen.getByRole("button", { name: "执行完整门禁校验" }),
  ).toBeDisabled();
  expect(action).not.toHaveBeenCalled();
  fireEvent.change(raw, { target: { value: '{"sample": "simulation-a"}' } });
  fireEvent.click(screen.getByRole("button", { name: "应用本地配置" }));
  fireEvent.click(screen.getByRole("button", { name: "执行完整门禁校验" }));
  await waitFor(() =>
    expect(action).toHaveBeenCalledWith("draft-a", "check", {
      expected_revision: 3,
      fixed_sample_runs: { sample: "simulation-a" },
      replay_run_ids: ["replay-a"],
    }),
  );
});
it("协作 Agent 选择辅助层不丢聊天输入；换 Agent 需明确放弃", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({
        items: ["a", "b"].map((id) => ({
          id,
          name: `Agent ${id}`,
          enabled: true,
          revision: 2,
          active_revision: 1,
          active_policy_ids: ["policy-a"],
          execution_available: true,
          config: defaultConfig(),
        })),
        total: 2,
      }),
    ),
  );
  const dirty = vi.fn();
  render(
    <MemoryRouter>
      <PolicyAssistant
        context={{
          policy_id: "policy-a",
          change_id: "draft-a",
          expected_revision: 3,
        }}
        dirty={false}
        onSettled={vi.fn()}
        onDirtyChange={dirty}
      />
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByRole("button", { name: "选择协作 Agent" }));
  await chooseSelect("协作 Agent", "Agent a");
  fireEvent.click(screen.getByRole("button", { name: "使用所选 Agent" }));
  fireEvent.change(screen.getByLabelText("协作消息"), {
    target: { value: "保留这条消息" },
  });
  fireEvent.click(screen.getByRole("button", { name: "选择协作 Agent" }));
  fireEvent.click(
    within(screen.getByRole("dialog")).getByRole("button", { name: "取消" }),
  );
  expect(screen.getByLabelText("协作消息")).toHaveValue("保留这条消息");
  fireEvent.click(screen.getByRole("button", { name: "选择协作 Agent" }));
  await chooseSelect("协作 Agent", "Agent b");
  fireEvent.click(screen.getByRole("button", { name: "使用所选 Agent" }));
  fireEvent.click(screen.getByRole("button", { name: "继续当前对话" }));
  expect(screen.getByLabelText("协作消息")).toHaveValue("保留这条消息");
  fireEvent.click(screen.getByRole("button", { name: "使用所选 Agent" }));
  fireEvent.click(screen.getByRole("button", { name: "放弃输入并切换 Agent" }));
  expect(await screen.findByText("会话 b")).toBeInTheDocument();
  expect(screen.getByLabelText("协作消息")).toHaveValue("");
});

it("策略 JSON 回调显式拒绝仍保留原始输入与父级 dirty，成功应用才解除", async () => {
  const apply = vi.fn().mockReturnValueOnce(false).mockReturnValueOnce(true);
  function Editor() {
    const inputs = usePolicyDraftInputs();
    return (
      <>
        <PolicyJsonEditor label="本地策略 JSON" value={{}} onApply={apply} />
        <p role="status">{inputs.blocking ? "存在未应用原文" : "全部已应用"}</p>
      </>
    );
  }
  render(
    <PolicyDraftInputs>
      <Editor />
    </PolicyDraftInputs>,
  );
  const raw = screen.getByRole("textbox", { name: "本地策略 JSON" });
  fireEvent.change(raw, { target: { value: '{"review": true}' } });
  fireEvent.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("配置未被应用");
  expect(raw).toHaveValue('{"review": true}');
  expect(screen.getByRole("status")).toHaveTextContent("存在未应用原文");
  fireEvent.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(screen.getByRole("status")).toHaveTextContent("全部已应用");
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("有效策略刷新并发读取详情与草稿，刷新中删除时只显示历史", async () => {
  detail();
  await screen.findByRole("heading", { name: "授信策略" });
  let resolveDetail:
    | ((value: typeof policy & { deleted_at: string }) => void)
    | undefined;
  vi.mocked(policyApi.detail).mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        resolveDetail = resolve;
      }),
  );
  fireEvent.click(screen.getByRole("button", { name: "刷新" }));
  await waitFor(() => expect(policyApi.changes).toHaveBeenCalledTimes(2));
  resolveDetail?.({ ...policy, deleted_at: "2026-10-27T11:00:00Z" });
  await screen.findByText(/策略已删除/);
  expect(
    screen.queryByRole("button", { name: "测试修改画布" }),
  ).not.toBeInTheDocument();
});
