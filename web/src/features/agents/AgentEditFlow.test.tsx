import { agentMessagePageFixture } from "../../test-support/agentMessagePage";
/** 编辑页以服务器修订作保存基线；保存和发布都保留章节，失败不能重复提交已完成操作。 */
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
import { z } from "zod";
import { AgentEditPage } from "./AgentEditPage";
import { agentConfigSchema, defaultConfig, type Agent } from "./types";
import { chooseSelect } from "../../test-support/select";

const access = vi.hoisted(() => ({ permissions: ["read", "edit", "publish"] }));
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "user", tenant_id: "tenant" },
    can: (permission: string) => access.permissions.includes(permission),
  }),
}));

const updateSchema = z.object({
  expected_revision: z.number(),
  name: z.string(),
  description: z.string(),
  enabled: z.boolean(),
  visibility: z.enum(["private", "tenant"]),
  config: agentConfigSchema,
});
let agent: Agent;
let patches: z.infer<typeof updateSchema>[];
let publications: number[];
let failPatch: boolean;
let failPublish: boolean;
let failPublishedRead: boolean;

beforeEach(() => {
  sessionStorage.clear();
  access.permissions = ["read", "edit", "publish"];
  agent = {
    id: "profile",
    name: "策略助手",
    description: "现有说明",
    enabled: true,
    revision: 2,
    active_revision: 1,
    config: defaultConfig(),
  };
  patches = [];
  publications = [];
  failPatch = false;
  failPublish = false;
  failPublishedRead = false;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      if (
        url === "/admin/riskcenter/agents/profile" &&
        options?.method === "PATCH"
      ) {
        const command = updateSchema.parse(JSON.parse(String(options.body)));
        patches.push(command);
        if (failPatch || command.expected_revision !== agent.revision)
          return Response.json(
            {
              error: {
                code: "REVISION_CONFLICT",
                message: "配置已被其他修改更新",
              },
            },
            { status: 409 },
          );
        agent = {
          ...agent,
          name: command.name,
          description: command.description,
          enabled: command.enabled,
          visibility: command.visibility,
          config: command.config,
          revision: agent.revision + 1,
          dependency_notice: null,
          dependency_bindings: null,
        };
        return Response.json(agent);
      }
      if (
        url === "/admin/riskcenter/agents/profile/publish" &&
        options?.method === "POST"
      ) {
        const command = z
          .object({ expected_revision: z.number() })
          .parse(JSON.parse(String(options.body)));
        publications.push(command.expected_revision);
        if (failPublish)
          return Response.json(
            {
              error: {
                code: "AGENT_RESOURCE_DENIED",
                message: "新建策略尚未授予当前租户范围",
              },
            },
            { status: 403 },
          );
        agent = { ...agent, active_revision: agent.revision };
        return Response.json(agent);
      }
      if (url === "/admin/riskcenter/agents/profile") {
        if (failPublishedRead && publications.length)
          throw new TypeError("发布状态读取失败");
        return Response.json(agent);
      }
      if (url.startsWith("/admin/riskcenter/model-connections/cli/catalog?"))
        return Response.json({
          items: [],
          total: 0,
          revision: 2,
          provider: "cli",
          base_url: "codex",
        });
      if (url.startsWith("/admin/riskcenter/model-connections?"))
        return Response.json({
          items: [{ id: "cli", name: "Codex", enabled: true }],
          total: 1,
        });
      if (url.startsWith("/admin/riskcenter/agent-threads?"))
        return Response.json({
          items: [
            {
              id: "thread",
              profile_id: "profile",
              title: "本地调试",
              active_run_id: null,
              profile_revision: 2,
            },
          ],
          total: 1,
        });
      if (new URL(url, "http://localhost").pathname.endsWith("/messages/page"))
        return Response.json(
          agentMessagePageFixture({ items: [], total: 0 }, url),
        );
      if (
        url === "/admin/riskcenter/agent-threads/thread/messages" ||
        url.startsWith("/admin/riskcenter/agents/profile/versions?")
      )
        return Response.json({ items: [], total: 0 });
      throw new Error(`未声明请求 ${url}`);
    }),
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

function mount() {
  const router = createMemoryRouter(
    [
      { path: "/agents/:id/edit", element: <AgentEditPage /> },
      { path: "/elsewhere", element: <h1>其他页面</h1> },
    ],
    { initialEntries: ["/agents/profile/edit?returnTo=%2Fagents%3Fpage%3D3"] },
  );
  render(<RouterProvider router={router} />);
  return router;
}

async function editMemory() {
  fireEvent.click(await screen.findByRole("tab", { name: "记忆" }));
  const input = screen.getByLabelText("跨会话经验保留期（天）");
  fireEvent.change(input, { target: { value: "31" } });
  return input;
}

async function saveDraft(revision: number) {
  fireEvent.click(screen.getByRole("button", { name: "保存草稿" }));
  await screen.findByText(`草稿 r${revision} · 发布 1`);
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "保存草稿" })).toBeDisabled(),
  );
}

it("连续保存采用新CAS，保留当前章节与输入实例，保存本身不发布", async () => {
  const router = mount();
  const input = await editMemory();
  await saveDraft(3);
  expect(router.state.location.pathname).toBe("/agents/profile/edit");
  expect(router.state.location.search).toBe("?returnTo=%2Fagents%3Fpage%3D3");
  expect(screen.getByRole("tab", { name: "记忆" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(screen.getByLabelText("跨会话经验保留期（天）")).toBe(input);
  expect(input).toHaveValue(31);
  expect(publications).toEqual([]);
  fireEvent.change(input, { target: { value: "32" } });
  await saveDraft(4);
  expect(patches.map((item) => item.expected_revision)).toEqual([2, 3]);
  expect(agent.config.memory.retention_days).toBe(32);
  expect(publications).toEqual([]);
  await act(() => router.navigate("/elsewhere"));
  await screen.findByRole("heading", { name: "其他页面" });
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
});

it("保存后同页直接发布准确修订，成功后仍保留当前章节与表单实例", async () => {
  const router = mount();
  const input = await editMemory();
  expect(screen.getByRole("button", { name: "发布配置" })).toBeDisabled();
  await saveDraft(3);
  fireEvent.click(screen.getByRole("button", { name: "发布配置" }));
  expect(publications).toEqual([]);
  fireEvent.click(screen.getByRole("button", { name: "确认发布配置" }));
  await screen.findByText("草稿 r3 · 发布 3");
  await waitFor(() =>
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
  );
  expect(publications).toEqual([3]);
  expect(patches).toHaveLength(1);
  expect(router.state.location.pathname).toBe("/agents/profile/edit");
  expect(screen.getByRole("tab", { name: "记忆" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(screen.getByLabelText("跨会话经验保留期（天）")).toBe(input);
  expect(input).toHaveValue(31);
});

it("发布拒绝不丢已保存草稿或重发保存，取消后可继续编辑", async () => {
  mount();
  const input = await editMemory();
  await saveDraft(3);
  failPublish = true;
  fireEvent.click(screen.getByRole("button", { name: "发布配置" }));
  fireEvent.click(screen.getByRole("button", { name: "确认发布配置" }));
  await screen.findByText(/新建策略尚未授予当前租户范围/);
  expect(screen.getByText("草稿 r3 · 发布 1")).toBeInTheDocument();
  expect(patches).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  expect(screen.getByLabelText("跨会话经验保留期（天）")).toBe(input);
  expect(input).toHaveValue(31);
  fireEvent.change(input, { target: { value: "32" } });
  await saveDraft(4);
  expect(patches.map((item) => item.expected_revision)).toEqual([2, 3]);
  expect(publications).toEqual([3]);
});

it("发布已提交但重读失败时，同次确认只重读且保留当前章节", async () => {
  mount();
  await editMemory();
  await saveDraft(3);
  failPublishedRead = true;
  fireEvent.click(screen.getByRole("button", { name: "发布配置" }));
  fireEvent.click(screen.getByRole("button", { name: "确认发布配置" }));
  await screen.findByText(/操作已提交，但状态刷新失败/);
  expect(publications).toEqual([3]);
  failPublishedRead = false;
  fireEvent.click(screen.getByRole("button", { name: "确认发布配置" }));
  await screen.findByText("草稿 r3 · 发布 3");
  expect(publications).toEqual([3]);
  expect(patches).toHaveLength(1);
  expect(screen.getByRole("tab", { name: "记忆" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
});

it("保存冲突保留当前草稿和章节，不能发布未保存内容", async () => {
  const router = mount();
  const input = await editMemory();
  failPatch = true;
  fireEvent.click(screen.getByRole("button", { name: "保存草稿" }));
  await screen.findByText(/配置已被其他修改更新/);
  expect(input).toHaveValue(31);
  expect(router.state.location.pathname).toBe("/agents/profile/edit");
  expect(screen.getByText("草稿 r2 · 发布 1")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "发布配置" })).toBeDisabled();
  expect(publications).toEqual([]);
  await act(() => router.navigate("/elsewhere"));
  await screen.findByRole("alertdialog", { name: "离开前放弃未保存的修改？" });
  fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(screen.getByLabelText("跨会话经验保留期（天）")).toBe(input);
});

it("没有发布权限时即使草稿已保存也不能开启发布确认", async () => {
  access.permissions = ["read", "edit"];
  mount();
  await editMemory();
  await saveDraft(3);
  expect(screen.getByRole("button", { name: "发布配置" })).toBeDisabled();
  expect(publications).toEqual([]);
});

it("保存其他章节不重挂调试会话或丢未发送消息，消息仍参与离页保护", async () => {
  access.permissions.push("execute");
  const router = mount();
  fireEvent.click(await screen.findByRole("tab", { name: "调试" }));
  await chooseSelect("会话", "本地调试");
  const message = screen.getByLabelText("消息");
  await waitFor(() => expect(message).toBeEnabled());
  fireEvent.change(message, { target: { value: "尚未发送的调试消息" } });
  fireEvent.click(screen.getByRole("tab", { name: "基本信息" }));
  fireEvent.change(screen.getByLabelText("说明"), {
    target: { value: "更新说明" },
  });
  await saveDraft(3);
  fireEvent.click(screen.getByRole("tab", { name: "调试" }));
  expect(screen.getByLabelText("消息")).toBe(message);
  expect(message).toHaveValue("尚未发送的调试消息");
  await act(() => router.navigate("/elsewhere"));
  await screen.findByRole("alertdialog", { name: "离开前放弃未保存的修改？" });
  fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(message).toHaveValue("尚未发送的调试消息");
  expect(patches).toHaveLength(1);
  expect(publications).toEqual([]);
});

it("已发布的 CLI 连接升级后，配置未改动也能保存新草稿再发布", async () => {
  agent.revision = 1;
  agent.config.model.connection_id = "cli";
  agent.config.model.model_id = "demo";
  agent.config.model.retry.max_retries = 0;
  agent.dependency_bindings = { model_revision: 1 };
  agent.dependency_notice =
    "当前 CLI 固定在 r1，连接最新为 r2。请先保存草稿再发布。";
  mount();
  expect(await screen.findByText(/当前 CLI 固定在 r1/)).toBeVisible();
  fireEvent.click(screen.getByRole("tab", { name: "模型" }));
  expect(
    await screen.findByText(/当前已固定修订 r1 · 连接最新修订 r2/),
  ).toBeVisible();
  expect(screen.getByRole("button", { name: "保存草稿" })).toBeEnabled();
  await saveDraft(2);
  expect(patches[0].expected_revision).toBe(1);
  expect(patches[0].config.model.connection_id).toBe("cli");
  fireEvent.click(screen.getByRole("button", { name: "发布配置" }));
  fireEvent.click(screen.getByRole("button", { name: "确认发布配置" }));
  await waitFor(() => expect(publications).toEqual([2]));
  expect(patches).toHaveLength(1);
});

it("CLI 模型选择器明确提示关闭重试", async () => {
  agent.config.model.connection_id = "cli";
  agent.config.model.retry.max_retries = 2;
  mount();
  fireEvent.click(await screen.findByRole("tab", { name: "模型" }));
  expect(await screen.findByText(/CLI 不支持自动重试/)).toBeVisible();
});
