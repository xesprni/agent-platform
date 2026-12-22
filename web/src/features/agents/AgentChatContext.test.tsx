import { agentMessagePageFixture } from "../../test-support/agentMessagePage";
import {
  chooseSelect,
  findSelectOption,
  readSelectedValue,
} from "../../test-support/select";
/** 策略侧栏复用会话时不能沿用其他候选，创建与发送均携带显式上下文。 */
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { AgentChat } from "./AgentChat";
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "u", tenant_id: "t" }, can: () => true }),
}));
vi.mock("./useAgentEvents", () => ({
  useAgentEvents: () => ({ events: [], error: "", connected: false }),
}));
vi.mock("./AgentThreadPurge", () => ({ AgentThreadPurge: () => null }));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

it("候选切换隔离已有选择，发送绑定当前候选修订", async () => {
  const bodies: unknown[] = [];
  const contextA = {
    policy_id: "policy",
    change_id: "a",
    expected_revision: 1,
  };
  const contextB = {
    policy_id: "policy",
    change_id: "b",
    expected_revision: 3,
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      if (options?.method === "POST") {
        bodies.push(JSON.parse(String(options.body)));
        return Response.json({ id: "run", status: "QUEUED" });
      }
      if (String(url) === "/admin/riskcenter/agents/p")
        return Response.json({ active_revision: 1 });
      if (String(url).endsWith("/versions/1"))
        return Response.json({
          revision: 1,
          published: true,
          config: { prompt: { input_mode: "text" }, memory: { enabled: true } },
        });
      if (String(url).split("?")[0].endsWith("/versions"))
        return Response.json({ items: [], total: 0 });
      if (String(url).includes("/agent-threads?"))
        return Response.json({
          items: [
            {
              id: "thread-a",
              profile_id: "p",
              title: "候选 A 会话",
              active_run_id: null,
              profile_revision: 1,
              input_mode: "text",
              policy_context: contextA,
            },
            {
              id: "thread-b",
              profile_id: "p",
              title: "候选 B 会话",
              active_run_id: null,
              profile_revision: 1,
              input_mode: "text",
              policy_context: contextB,
            },
          ],
          total: 2,
        });
      if (
        new URL(String(url), "http://localhost").pathname.endsWith(
          "/messages/page",
        )
      )
        return Response.json(
          agentMessagePageFixture({ items: [], total: 0 }, String(url)),
        );
      throw new Error(String(url));
    }),
  );
  const view = render(
    <AgentChat key="a" profileId="p" revision={1} policyContext={contextA} />,
  );
  await findSelectOption("会话", "候选 A 会话");
  expect(
    screen.queryByRole("option", { name: "候选 B 会话" }),
  ).not.toBeInTheDocument();
  await chooseSelect(screen.getByLabelText("会话"), "候选 A 会话");
  view.rerender(
    <AgentChat key="b" profileId="p" revision={1} policyContext={contextB} />,
  );
  await findSelectOption("会话", "候选 B 会话");
  expect(readSelectedValue(screen.getByLabelText("会话"))).toBe("");
  expect(
    screen.queryByRole("option", { name: "候选 A 会话" }),
  ).not.toBeInTheDocument();
  await chooseSelect(screen.getByLabelText("会话"), "候选 B 会话");
  fireEvent.change(screen.getByLabelText("消息"), {
    target: { value: "调整当前候选" },
  });
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "发送" })).toBeEnabled(),
  );
  fireEvent.click(screen.getByRole("button", { name: "发送" }));
  await waitFor(() => expect(bodies).toHaveLength(1));
  expect(bodies[0]).toMatchObject({
    policy_context: contextB,
    content: "调整当前候选",
  });
  expect(bodies[0]).not.toHaveProperty("debug_revision");
});
