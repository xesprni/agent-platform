import { agentMessagePageFixture } from "../../test-support/agentMessagePage";
/** 使用真实聊天、消息输入和SSE；只隔离第三方画布与网络，验证视图切换保留运行实例。 */
import { useState } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { chooseSelect, readSelectedValue } from "../../test-support/select";
import { TestStorage } from "../../test-support/storage";
import { PolicyDetail } from "./PolicyDetail";
import { emptyBundle, policyApi } from "./api";
import { defaultConfig } from "../agents/types";
import { PolicyDependenciesDrawer } from "./PolicyDependenciesDrawer";

const auth = vi.hoisted(() => ({
  id: "user-a",
  execute: true,
  listeners: new Set<() => void>(),
}));
vi.mock("../auth/AuthProvider", async () => {
  const { useSyncExternalStore } = await import("react");
  return {
    useAuth: () => {
      const id = useSyncExternalStore(
        (listener) => {
          auth.listeners.add(listener);
          return () => {
            auth.listeners.delete(listener);
          };
        },
        () => auth.id,
      );
      return {
        user: { tenant_id: "tenant", id },
        can: (permission: string) => permission !== "execute" || auth.execute,
      };
    },
  };
});
vi.mock("./PolicyCanvas", () => ({
  default: function TestPolicyCanvas() {
    const [position, setPosition] = useState("");
    const [dependenciesOpen, setDependenciesOpen] = useState(false);
    return (
      <>
        <label>
          画布视图位置
          <input
            value={position}
            onChange={(event) => setPosition(event.target.value)}
          />
        </label>
        <button onClick={() => setDependenciesOpen(true)}>
          查看画布数据依赖
        </button>
        <PolicyDependenciesDrawer
          open={dependenciesOpen}
          dependencies={[]}
          onClose={() => setDependenciesOpen(false)}
          onLocate={() => undefined}
        />
      </>
    );
  },
}));

let active = false;
let streamController: ReadableStreamDefaultController<Uint8Array> | undefined;
const streamSignals: AbortSignal[] = [];
const requests: { path: string; method: string }[] = [];
const context = {
  policy_id: "policy",
  change_id: "draft-a",
  expected_revision: 1,
};
beforeEach(() => {
  vi.stubGlobal("localStorage", new TestStorage());
  active = false;
  auth.id = "user-a";
  auth.execute = true;
  streamSignals.length = 0;
  requests.length = 0;
  sessionStorage.clear();
  localStorage.clear();
  vi.spyOn(policyApi, "detail").mockResolvedValue({
    id: "policy",
    name: "保稿策略",
    scenario: "test",
    active_version: 1,
  });
  vi.spyOn(policyApi, "changes").mockResolvedValue({
    items: [
      {
        id: "draft-a",
        policy_id: "policy",
        revision: 1,
        status: "DRAFT",
        bundle: emptyBundle(),
        base_version: 1,
      },
      {
        id: "draft-b",
        policy_id: "policy",
        revision: 1,
        status: "DRAFT",
        bundle: emptyBundle(),
        base_version: 1,
      },
    ],
    total: 2,
  });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      const path = String(url).replace("/admin/riskcenter", "");
      requests.push({ path, method: options?.method ?? "GET" });
      if (path.startsWith("/agents?"))
        return Response.json({
          items: [
            {
              id: "profile",
              name: "协作助手",
              enabled: true,
              revision: 1,
              active_revision: 1,
              active_policy_ids: ["policy"],
              execution_available: true,
              config: defaultConfig(),
            },
          ],
          total: 1,
        });
      if (path === "/agents/profile")
        return Response.json({ active_revision: 1 });
      if (path === "/agents/profile/versions/1")
        return Response.json({
          revision: 1,
          published: true,
          config: { prompt: { input_mode: "json" }, memory: { enabled: true } },
        });
      if (path.startsWith("/agent-threads?"))
        return Response.json({
          items: [
            {
              id: "thread",
              profile_id: "profile",
              title: "当前候选会话",
              policy_context: context,
              profile_revision: 1,
              input_mode: "json",
              active_run_id: active ? "active-run" : null,
            },
          ],
          total: 1,
        });
      if (new URL(path, "http://localhost").pathname.endsWith("/messages/page"))
        return Response.json(
          agentMessagePageFixture(
            {
              items: [
                {
                  id: "message",
                  role: "assistant",
                  content: "已保存的协作消息",
                },
              ],
              total: 1,
            },
            url,
          ),
        );
      if (path.endsWith("/purge"))
        return Response.json({
          thread_id: "thread",
          state: "ACTIVE",
          phase: null,
          requested_at: null,
          completed_at: null,
          error_code: null,
          retains_business_evidence: true,
        });
      if (path.endsWith("/events")) {
        const signal = options?.signal;
        if (!signal) throw new Error("事件订阅必须能够取消。");
        streamSignals.push(signal);
        return new Response(
          new ReadableStream<Uint8Array>({
            start(controller) {
              streamController = controller;
              signal.addEventListener("abort", () => controller.close(), {
                once: true,
              });
            },
          }),
          { headers: { "Content-Type": "text/event-stream" } },
        );
      }
      if (path === "/agent-runs/active-run/steering")
        return Response.json({ items: [], total: 0 });
      if (path === "/agent-runs/active-run")
        return Response.json({
          id: "active-run",
          status: "RUNNING",
          writer_stopped: false,
        });
      if (path.includes("/versions"))
        return Response.json({ items: [], total: 0 });
      throw new Error(`未声明的测试请求：${path}`);
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  sessionStorage.clear();
  localStorage.clear();
  vi.unstubAllGlobals();
});
function mount(initialEntries = ["/policies/policy?view=assistant"]) {
  const router = createMemoryRouter(
    [
      { path: "/policies/:id", element: <PolicyDetail /> },
      { path: "/policies", element: <p>策略目录</p> },
    ],
    { initialEntries },
  );
  render(<RouterProvider router={router} />);
  return router;
}
async function selectConversation() {
  fireEvent.click(
    await screen.findByRole("button", { name: "选择协作 Agent" }),
  );
  await chooseSelect("协作 Agent", "协作助手");
  fireEvent.click(screen.getByRole("button", { name: "使用所选 Agent" }));
  await chooseSelect("会话", "当前候选会话");
  await screen.findByText("已保存的协作消息");
}
it.each(["validation", "assistant"])(
  "历史切换到 %s 时隐藏编排抽屉并释放锁，返回恢复原抽屉和画布状态",
  async (hiddenView) => {
    const router = mount([
      `/policies/policy?view=${hiddenView}`,
      "/policies/policy?view=orchestration",
    ]);
    const position = await screen.findByLabelText("画布视图位置");
    fireEvent.change(position, { target: { value: "节点3 / 缩放80%" } });
    fireEvent.click(screen.getByRole("button", { name: "查看画布数据依赖" }));
    const drawer = screen.getByRole("dialog", { name: "数据依赖 · 0 组" });
    expect(document.body.style.overflow).toBe("hidden");
    await act(async () => {
      await router.navigate(-1);
    });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(document.body.style.overflow).toBe("");
    expect(drawer).not.toBeVisible();
    await act(async () => {
      await router.navigate(1);
    });
    expect(screen.getByRole("dialog", { name: "数据依赖 · 0 组" })).toBe(
      drawer,
    );
    expect(position).toHaveValue("节点3 / 缩放80%");
    fireEvent.click(screen.getByRole("button", { name: "关闭侧栏" }));
    expect(document.body.style.overflow).toBe("");
    expect(requests.filter((item) => item.method !== "GET")).toHaveLength(0);
  },
);
it("三视图和历史POP保留未应用JSON、模拟输入及真实聊天输入，实际离开只有一份保护", async () => {
  const router = mount();
  await selectConversation();
  fireEvent.change(screen.getByLabelText("附加说明（可选）"), {
    target: { value: "尚未发送" },
  });
  fireEvent.change(screen.getByLabelText("结构化 JSON 输入"), {
    target: { value: '{"subject":"pending"}' },
  });
  fireEvent.click(screen.getByRole("tab", { name: "流程编排" }));
  fireEvent.click(await screen.findByRole("button", { name: "完整配置" }));
  const raw = screen.getByRole("textbox", { name: /完整策略包/ });
  fireEvent.change(raw, { target: { value: "{尚未应用" } });
  fireEvent.click(screen.getByRole("tab", { name: "调试与记录" }));
  fireEvent.click(screen.getByRole("button", { name: "模拟与 trace" }));
  const simulation = screen.getByLabelText("模拟输入（只执行已保存修订）");
  fireEvent.change(simulation, { target: { value: '{"sample":"local"}' } });
  fireEvent.click(screen.getByRole("tab", { name: "Agent 协作" }));
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  expect(screen.getByLabelText("附加说明（可选）")).toHaveValue("尚未发送");
  expect(screen.getByLabelText("结构化 JSON 输入")).toHaveValue(
    '{"subject":"pending"}',
  );
  expect(readSelectedValue("会话")).toBe("thread");
  await act(async () => {
    await router.navigate(-1);
  });
  expect(simulation).toBeVisible();
  expect(simulation).toHaveValue('{"sample":"local"}');
  await act(async () => {
    await router.navigate(-1);
  });
  expect(raw).toBeVisible();
  expect(raw).toHaveValue("{尚未应用");
  fireEvent.click(screen.getByRole("button", { name: "结果输出" }));
  expect(screen.getAllByRole("alertdialog")).toHaveLength(1);
  await act(async () => {
    await router.navigate(-1);
  });
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  expect(screen.getByLabelText("附加说明（可选）")).toHaveValue("尚未发送");
  fireEvent.click(screen.getByRole("tab", { name: "流程编排" }));
  expect(raw).toBeVisible();
  expect(raw).toHaveValue("{尚未应用");
  await act(async () => {
    await router.navigate("/policies/policy?change=draft-b");
  });
  expect(screen.getAllByRole("alertdialog")).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(raw).toHaveValue("{尚未应用");
  expect(requests.filter((item) => item.method !== "GET")).toHaveLength(0);
});
it("活动运行在隐藏期间继续同一个SSE，返回保留事件与画布视图，换身份立即释放旧订阅", async () => {
  active = true;
  const router = mount(["/policies/policy", "/policies/policy?view=assistant"]);
  await selectConversation();
  await waitFor(() => expect(streamSignals).toHaveLength(1));
  expect(screen.getByRole("button", { name: "插队发送" })).toBeEnabled();
  expect(screen.getByRole("button", { name: "停止" })).toBeEnabled();
  expect(screen.getByLabelText("纠正消息")).toBeEnabled();
  const messagesNode = document.querySelector(".messages");
  const composerNode = document.querySelector(".agent-message-composer");
  fireEvent.click(screen.getByRole("button", { name: "会话与设置" }));
  expect(
    screen.getByRole("dialog", { name: "会话与设置" }).closest(".chat-layout"),
  ).toBeNull();
  await act(async () => {
    await router.navigate(-1);
  });
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(document.body.style.overflow).toBe("");
  expect(streamSignals).toHaveLength(1);
  expect(streamSignals[0].aborted).toBe(false);
  await act(async () => {
    await router.navigate(1);
  });
  expect(screen.getByRole("dialog", { name: "会话与设置" })).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "关闭侧栏" }));
  expect(document.querySelector(".messages")).toBe(messagesNode);
  expect(document.querySelector(".agent-message-composer")).toBe(composerNode);
  expect(streamSignals).toHaveLength(1);
  fireEvent.click(screen.getByRole("tab", { name: "流程编排" }));
  const position = await screen.findByLabelText("画布视图位置");
  fireEvent.change(position, { target: { value: "节点3 / 缩放80%" } });
  act(() =>
    streamController?.enqueue(
      new TextEncoder().encode(
        `data: ${JSON.stringify({ id: "active-run:1", sequence: 1, type: "message.delta", payload: { content: "隐藏期间收到的证据" } })}\n\n`,
      ),
    ),
  );
  fireEvent.click(screen.getByRole("tab", { name: "Agent 协作" }));
  await screen.findByText("隐藏期间收到的证据");
  expect(streamSignals).toHaveLength(1);
  expect(streamSignals[0].aborted).toBe(false);
  expect(screen.getByRole("button", { name: "插队发送" })).toBeEnabled();
  expect(screen.getByRole("button", { name: "停止" })).toBeEnabled();
  expect(screen.getByLabelText("纠正消息")).toBeEnabled();
  fireEvent.click(screen.getByRole("tab", { name: "流程编排" }));
  expect(position).toHaveValue("节点3 / 缩放80%");
  act(() => {
    auth.id = "user-b";
    auth.listeners.forEach((listener) => listener());
  });
  expect(streamSignals[0].aborted).toBe(true);
  expect(screen.queryByText("隐藏期间收到的证据")).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "停止" }),
  ).not.toBeInTheDocument();
  expect(requests.filter((item) => item.method !== "GET")).toHaveLength(0);
});

it("离开路由只断开观察，从目录无view重进自动恢复协作视图、Agent和活动会话且不取消", async () => {
  active = true;
  const router = mount();
  await selectConversation();
  await waitFor(() => expect(streamSignals).toHaveLength(1));
  await act(async () => {
    await router.navigate("/policies");
  });
  await screen.findByText("策略目录");
  expect(streamSignals[0].aborted).toBe(true);
  expect(requests.filter((item) => item.method !== "GET")).toHaveLength(0);
  await act(async () => {
    await router.navigate("/policies/policy?change=draft-a");
  });
  await screen.findByText("已保存的协作消息");
  expect(screen.getByRole("tab", { name: "Agent 协作" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(router.state.location.search).toBe("?change=draft-a");
  expect(readSelectedValue("会话")).toBe("thread");
  await waitFor(() => expect(streamSignals).toHaveLength(2));
  expect(streamSignals[1].aborted).toBe(false);
  expect(screen.getByRole("button", { name: "插队发送" })).toBeEnabled();
  expect(screen.getByRole("button", { name: "停止" })).toBeEnabled();
  expect(screen.getByLabelText("纠正消息")).toBeEnabled();
  expect(
    requests.some(
      (item) =>
        item.path.includes("profile_id=profile") &&
        item.path.startsWith("/agents?"),
    ),
  ).toBe(true);
  act(() =>
    streamController?.enqueue(
      new TextEncoder().encode(
        `data: ${JSON.stringify({ id: "active-run:2", sequence: 2, type: "message.delta", payload: { content: "后台仍在执行，恢复观察" } })}\n\n`,
      ),
    ),
  );
  await screen.findByText("后台仍在执行，恢复观察");
  expect(requests).toContainEqual({
    path: "/agent-runs/active-run/steering",
    method: "GET",
  });
  expect(requests.filter((item) => item.method !== "GET")).toHaveLength(0);
});

it("显式工作视图覆盖保存偏好，新身份及失去执行权限回到可用默认", async () => {
  const router = mount();
  await selectConversation();
  await act(async () => {
    await router.navigate("/policies");
  });
  await act(async () => {
    await router.navigate("/policies/policy?view=validation");
  });
  await screen.findByRole("tab", { name: "调试与记录" });
  expect(screen.getByRole("tab", { name: "调试与记录" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  fireEvent.click(screen.getByRole("tab", { name: "Agent 协作" }));
  await screen.findByText("已保存的协作消息");
  await act(async () => {
    await router.navigate("/policies");
  });
  act(() => {
    auth.id = "user-b";
    auth.listeners.forEach((listener) => listener());
  });
  await act(async () => {
    await router.navigate("/policies/policy");
  });
  await screen.findByRole("tab", { name: "流程编排" });
  expect(screen.getByRole("tab", { name: "流程编排" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  await act(async () => {
    await router.navigate("/policies");
  });
  act(() => {
    auth.id = "user-a";
    auth.execute = false;
    auth.listeners.forEach((listener) => listener());
  });
  await act(async () => {
    await router.navigate("/policies/policy");
  });
  await screen.findByRole("tab", { name: "流程编排" });
  expect(screen.getByRole("tab", { name: "流程编排" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(
    screen.queryByRole("tab", { name: "Agent 协作" }),
  ).not.toBeInTheDocument();
  expect(requests.filter((item) => item.method !== "GET")).toHaveLength(0);
});

it("切候选先保护未发送消息，确认后URL固定新候选且不再叠加路由确认", async () => {
  const router = mount();
  await selectConversation();
  fireEvent.change(screen.getByLabelText("附加说明（可选）"), {
    target: { value: "不能串到下一候选" },
  });
  await chooseSelect("变更草稿", "draft-b · DRAFT · r1");
  expect(screen.getAllByRole("alertdialog")).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "继续当前草稿" }));
  expect(screen.getByLabelText("附加说明（可选）")).toHaveValue(
    "不能串到下一候选",
  );
  await chooseSelect("变更草稿", "draft-b · DRAFT · r1");
  fireEvent.click(screen.getByRole("button", { name: "放弃消息并切换草稿" }));
  await waitFor(() =>
    expect(
      new URLSearchParams(router.state.location.search).get("change"),
    ).toBe("draft-b"),
  );
  await screen.findByRole("button", { name: "选择协作 Agent" });
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  // Agent偏好按策略保留，但候选切换不能带入旧会话及未发送正文。
  expect(await screen.findByLabelText("附加说明（可选）")).toHaveValue("");
  expect(readSelectedValue("会话")).toBe("");
  expect(requests.filter((item) => item.method !== "GET")).toHaveLength(0);
});
