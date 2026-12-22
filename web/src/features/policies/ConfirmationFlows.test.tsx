/** 六条高影响动作共享站内确认协议：取消零写入、CAS、错误保留、防重复与权威重读。 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { ChangeEditor } from "./ChangeEditor";
import { PolicyDetail } from "./PolicyDetail";
import { RunDetail } from "../runs/RunDetail";
import { AgentEditPage } from "../agents/AgentEditPage";
import { AgentDetail } from "../agents/AgentDetail";
import { defaultConfig } from "../agents/types";
import { emptyBundle } from "./api";
import type { Change } from "../../api/contracts";
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({ can: () => true }),
}));
vi.mock("./PolicyCanvas", () => ({ default: () => <div>测试画布</div> }));
vi.mock("./RuleSetEditor", () => ({ default: () => <div>测试规则</div> }));
const candidate: Change = {
  id: "candidate-a",
  policy_id: "policy-a",
  revision: 3,
  status: "IN_REVIEW",
  bundle: emptyBundle(),
  base_version: 1,
  content_digest: "hash",
  check_report: {
    revision: 3,
    content_digest: "hash",
    base_version: 1,
    requirements_digest: "req",
    passed: true,
    checks: [{ name: "compile", required: true, status: "PASSED" }],
    evidence: { fixed_sample_runs: {}, replay_run_ids: [] },
  },
};
interface Flow {
  name: string;
  trigger: string;
  confirm: string;
  path: string;
  page:
    | "approve"
    | "publish"
    | "policy"
    | "run"
    | "agent-publish"
    | "agent-rollback";
  body: Record<string, unknown>;
}
const flows: Flow[] = [
  {
    name: "人工批准",
    trigger: "人工批准",
    confirm: "确认批准",
    path: "/changes/candidate-a/approve",
    page: "approve",
    body: { expected_revision: 3 },
  },
  {
    name: "发布策略",
    trigger: "发布",
    confirm: "确认发布",
    path: "/changes/candidate-a/publish",
    page: "publish",
    body: { idempotency_key: expect.any(String) },
  },
  {
    name: "回滚策略",
    trigger: "回滚",
    confirm: "确认回滚",
    path: "/policies/policy-a/rollback",
    page: "policy",
    body: {
      target_version: 1,
      expected_version: 2,
      reason: "恢复基础版本",
      idempotency_key: expect.any(String),
    },
  },
  {
    name: "取消运行",
    trigger: "取消运行",
    confirm: "确认取消运行",
    path: "/runs/run-a/cancel",
    page: "run",
    body: {},
  },
  {
    name: "发布Agent",
    trigger: "发布配置",
    confirm: "确认发布配置",
    path: "/agents/agent-a/publish",
    page: "agent-publish",
    body: { expected_revision: 3 },
  },
  {
    name: "回退Agent",
    trigger: "回退已发布修订",
    confirm: "确认回退配置",
    path: "/agents/agent-a/rollback",
    page: "agent-rollback",
    body: { revision: 1 },
  },
];
const writes: { path: string; body: unknown }[] = [];
const reads: string[] = [];
let fail = false;
let delay = false;
let failRefresh = false;
let activeVersion = 2;
let complete: ((response: Response) => void) | undefined;
const reload = vi.fn(async () => undefined);
beforeEach(() => {
  writes.length = 0;
  reads.length = 0;
  fail = false;
  delay = false;
  failRefresh = false;
  activeVersion = 2;
  complete = undefined;
  reload.mockReset().mockResolvedValue(undefined);
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options?: RequestInit) => {
      const path = String(input).replace("/admin/riskcenter", "");
      if (options?.method === "POST") {
        writes.push({
          path,
          body:
            typeof options.body === "string" ? JSON.parse(options.body) : {},
        });
        if (delay)
          return new Promise<Response>((resolve) => {
            complete = resolve;
          });
        return fail
          ? Response.json(
              { error: { code: "CONFLICT", message: "版本冲突，请刷新" } },
              { status: 409 },
            )
          : Response.json({});
      }
      reads.push(path);
      if (failRefresh && writes.length)
        return Response.json(
          { error: { code: "UNAVAILABLE", message: "刷新暂不可用" } },
          { status: 503 },
        );
      if (path.startsWith("/agents/"))
        return Response.json({
          id: "agent-a",
          name: "分析助手",
          revision: 3,
          active_revision: 2,
          enabled: true,
          execution_available: true,
          config: defaultConfig(),
        });
      if (path.endsWith("/trace"))
        return Response.json({
          run_id: "run-a",
          business_id: null,
          trace: [],
          status: "RUNNING",
        });
      if (path.startsWith("/runs/"))
        return Response.json({
          id: "run-a",
          business_id: null,
          kind: "POLICY",
          status: "RUNNING",
        });
      if (path.includes("/versions"))
        return Response.json({ items: [], total: 0 });
      if (path.startsWith("/changes?"))
        return Response.json({ items: [candidate], total: 1 });
      return Response.json({
        id: "policy-a",
        name: "提现审核",
        scenario: "withdrawal",
        active_version: activeVersion,
      });
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
function mount(flow: Flow) {
  if (flow.page === "approve" || flow.page === "publish")
    return render(
      <ChangeEditor
        change={{
          ...candidate,
          status: flow.page === "approve" ? "IN_REVIEW" : "APPROVED",
        }}
        reload={reload}
      />,
    );
  const route =
    flow.page === "policy"
      ? "/policies/policy-a"
      : flow.page === "run"
        ? "/runs/run-a"
        : flow.page === "agent-publish"
          ? "/agents/agent-a/edit"
          : "/agents/agent-a?view=versions";
  return render(
    <RouterProvider
      router={createMemoryRouter(
        [
          { path: "/policies/:id", element: <PolicyDetail /> },
          { path: "/runs/:id", element: <RunDetail /> },
          { path: "/agents/:id", element: <AgentDetail /> },
          { path: "/agents/:id/edit", element: <AgentEditPage /> },
        ],
        { initialEntries: [route] },
      )}
    />,
  );
}
function role(flow: Flow) {
  return flow.page === "policy" ? "dialog" : "alertdialog";
}
function confirmButton(flow: Flow, dialog: HTMLElement) {
  return within(dialog).getByRole("button", {
    name: flow.page === "policy" ? /确认回滚|重新读取状态/ : flow.confirm,
  });
}
async function open(flow: Flow) {
  if (flow.page === "policy")
    fireEvent.click(await screen.findByRole("button", { name: "更多操作" }));
  if (flow.page === "agent-rollback")
    fireEvent.click(
      within(
        await screen.findByRole("region", { name: "配置版本与记录" }),
      ).getByRole("button", { name: "更多操作" }),
    );
  fireEvent.click(
    await screen.findByRole(
      flow.page === "agent-rollback" || flow.page === "policy"
        ? "menuitem"
        : "button",
      { name: flow.trigger },
    ),
  );
  const dialog = await screen.findByRole(role(flow));
  if (flow.page === "policy")
    fireEvent.change(within(dialog).getByLabelText("回滚原因"), {
      target: { value: "恢复基础版本" },
    });
  if (flow.page === "agent-rollback")
    fireEvent.change(within(dialog).getByLabelText("目标修订"), {
      target: { value: "1" },
    });
  return dialog;
}
describe.each(flows)("$name", (flow) => {
  it("取消零写入；确认保持原请求契约并刷新", async () => {
    mount(flow);
    let dialog = await open(flow);
    expect(writes).toHaveLength(0);
    fireEvent.click(within(dialog).getByRole("button", { name: "取消" }));
    if (flow.page === "policy")
      fireEvent.click(screen.getByRole("button", { name: "放弃修改并关闭" }));
    await waitFor(() =>
      expect(screen.queryByRole(role(flow))).not.toBeInTheDocument(),
    );
    expect(writes).toHaveLength(0);
    const readCount = reads.length;
    dialog = await open(flow);
    fireEvent.click(confirmButton(flow, dialog));
    await waitFor(() =>
      expect(screen.queryByRole(role(flow))).not.toBeInTheDocument(),
    );
    expect(writes).toEqual([{ path: flow.path, body: flow.body }]);
    if (flow.page === "approve" || flow.page === "publish")
      expect(reload).toHaveBeenCalledOnce();
    else expect(reads.length).toBeGreaterThan(readCount);
  });
  it("服务端失败保留上下文和错误，重试不更换幂等键", async () => {
    fail = true;
    mount(flow);
    const dialog = await open(flow);
    fireEvent.click(confirmButton(flow, dialog));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "版本冲突",
    );
    expect(screen.getByRole(role(flow))).toBeInTheDocument();
    fail = false;
    fireEvent.click(confirmButton(flow, dialog));
    await waitFor(() =>
      expect(screen.queryByRole(role(flow))).not.toBeInTheDocument(),
    );
    expect(writes).toHaveLength(2);
    expect(writes[1]).toEqual(writes[0]);
  });
  it("等待服务端期间重复点击不重复请求，也不可取消", async () => {
    delay = true;
    mount(flow);
    const dialog = await open(flow);
    const confirm = confirmButton(flow, dialog);
    fireEvent.click(confirm);
    fireEvent.click(confirm);
    expect(writes).toHaveLength(1);
    expect(within(dialog).getByRole("button", { name: "取消" })).toBeDisabled();
    expect(confirm).toBeDisabled();
    complete?.(Response.json({}));
    await waitFor(() =>
      expect(screen.queryByRole(role(flow))).not.toBeInTheDocument(),
    );
  });
  it("写入成功但刷新失败时保留确认，重试仅重读而不重复写入", async () => {
    mount(flow);
    const dialog = await open(flow);
    failRefresh = true;
    reload.mockRejectedValueOnce(new Error("刷新暂不可用"));
    fireEvent.click(confirmButton(flow, dialog));
    expect(
      (await within(dialog).findAllByRole("alert")).some((item) =>
        item.textContent?.includes("操作已提交，但状态刷新失败"),
      ),
    ).toBe(true);
    expect(writes).toHaveLength(1);
    failRefresh = false;
    fireEvent.click(confirmButton(flow, dialog));
    await waitFor(() =>
      expect(screen.queryByRole(role(flow))).not.toBeInTheDocument(),
    );
    expect(writes).toHaveLength(1);
  });
});
it("门禁校验等待异步刷新，并将刷新错误保留在页面", async () => {
  reload.mockRejectedValueOnce(new Error("刷新不可用，请重试"));
  render(
    <ChangeEditor change={{ ...candidate, status: "DRAFT" }} reload={reload} />,
  );
  fireEvent.click(screen.getByRole("button", { name: "检查门禁" }));
  fireEvent.click(screen.getByRole("button", { name: "补充 / 校验证据" }));
  fireEvent.click(screen.getByRole("button", { name: "执行完整门禁校验" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "刷新不可用，请重试",
  );
});
it("回滚成功改变生效版本后重新读取发布历史", async () => {
  const flow = flows[2];
  mount(flow);
  fireEvent.click(await screen.findByRole("button", { name: "版本与记录" }));
  await screen.findByRole("dialog");
  await waitFor(() =>
    expect(reads.filter((path) => path.includes("/versions"))).toHaveLength(1),
  );
  fireEvent.click(screen.getByRole("button", { name: "关闭侧栏" }));
  const dialog = await open(flow);
  await waitFor(() =>
    expect(reads.filter((path) => path.includes("/versions"))).toHaveLength(1),
  );
  activeVersion = 1;
  fireEvent.click(confirmButton(flow, dialog));
  await waitFor(() =>
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
  );
  fireEvent.click(screen.getByRole("button", { name: "版本与记录" }));
  await waitFor(() =>
    expect(reads.filter((path) => path.includes("/versions"))).toHaveLength(2),
  );
});
it("候选修订变化使旧确认立即失效，不执行旧请求", async () => {
  const view = render(<ChangeEditor change={candidate} reload={reload} />);
  await open(flows[0]);
  view.rerender(
    <ChangeEditor change={{ ...candidate, revision: 4 }} reload={reload} />,
  );
  await waitFor(() =>
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
  );
  expect(writes).toHaveLength(0);
});
