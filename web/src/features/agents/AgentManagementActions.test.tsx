import { chooseSelect, findSelectOption } from "../../test-support/select";
/** 管理写入的真实交互：固定来源、CAS冲突及提交成功后的只读重试。 */
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { AgentManagementActions } from "./AgentManagementActions";
import { defaultConfig, type Agent } from "./types";

const access = vi.hoisted(() => ({ allowed: true, userId: "user" }));
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    can: () => access.allowed,
    user: { id: access.userId, tenant_id: "tenant" },
  }),
}));
const agent: Agent = {
  id: "profile",
  name: "风险复核",
  enabled: true,
  revision: 114,
  active_revision: 83,
  execution_available: true,
  config: defaultConfig(),
};
const digest = "a".repeat(64);
function mount(reload = vi.fn(async () => undefined)) {
  return render(
    <MemoryRouter>
      <AgentManagementActions agent={agent} onReload={reload} />
    </MemoryRouter>,
  );
}
function revisionResponse(url: string) {
  return Response.json({
    items: [
      {
        revision: url.includes("offset=25") ? 83 : 114,
        digest,
        published: true,
      },
    ],
    total: 114,
  });
}
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  access.allowed = true;
  access.userId = "user";
});

it("分页选择旧修订，以真实摘要复制；刷新失败再次确认只读取，不重复写入", async () => {
  const bodies: unknown[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      if (options?.method === "POST") {
        bodies.push(JSON.parse(String(options.body)));
        return Response.json({
          ...agent,
          id: "copy",
          enabled: false,
          revision: 1,
          active_revision: null,
        });
      }
      return revisionResponse(url);
    }),
  );
  const reload = vi
    .fn()
    .mockRejectedValueOnce(new Error("读取暂不可用"))
    .mockResolvedValue(undefined);
  mount(reload);
  fireEvent.click(screen.getByRole("button", { name: "更多操作" }));
  expect(screen.getByRole("menu")).toHaveAccessibleDescription("风险复核");
  fireEvent.click(screen.getByRole("menuitem", { name: "复制" }));
  await findSelectOption("复制来源修订", "r114 · 曾发布");
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await findSelectOption("复制来源修订", "r83 · 曾发布");
  await chooseSelect(screen.getByLabelText("复制来源修订"), /^r83(?: ·|（|$)/);
  fireEvent.change(screen.getByLabelText("新 Agent 名称"), {
    target: { value: "旧版副本" },
  });
  fireEvent.click(screen.getByRole("button", { name: "确认复制为私有草稿" }));
  await screen.findByText(/操作已提交，但状态刷新失败/);
  expect(bodies).toEqual([
    {
      source_revision: 83,
      expected_source_digest: digest,
      name: "旧版副本",
      visibility: "private",
    },
  ]);
  fireEvent.click(screen.getByRole("button", { name: "确认复制为私有草稿" }));
  await waitFor(() =>
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
  );
  expect(bodies).toHaveLength(1);
  expect(reload).toHaveBeenCalledTimes(2);
  expect(
    screen.getByRole("link", { name: "查看复制的未发布配置" }),
  ).toHaveAttribute("href", "/agents/copy");
});

it("停用使用当前修订CAS，冲突保留原因和对话框", async () => {
  const bodies: unknown[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (_url: string, options?: RequestInit) => {
      bodies.push(JSON.parse(String(options?.body)));
      return Response.json(
        { error: { code: "REVISION_CONFLICT", message: "修订已变化，请刷新" } },
        { status: 409 },
      );
    }),
  );
  const reload = vi.fn(async () => undefined);
  mount(reload);
  fireEvent.click(screen.getByRole("switch", { name: "风险复核启用状态" }));
  fireEvent.change(screen.getByLabelText("启停原因"), {
    target: { value: "暂停新增任务复核" },
  });
  fireEvent.click(screen.getByRole("button", { name: "确认停用" }));
  await screen.findByText(/修订已变化，请刷新/);
  expect(screen.getByLabelText("启停原因")).toHaveValue("暂停新增任务复核");
  expect(bodies).toEqual([
    { expected_revision: 114, enabled: false, reason: "暂停新增任务复核" },
  ]);
  expect(reload).not.toHaveBeenCalled();
});

it("网络结果未知时同次确认不重新发送写入", async () => {
  let writes = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      if (options?.method === "POST") {
        writes++;
        throw new TypeError("网络中断");
      }
      return revisionResponse(url);
    }),
  );
  mount();
  fireEvent.click(screen.getByRole("button", { name: "更多操作" }));
  fireEvent.click(screen.getByRole("menuitem", { name: "复制" }));
  await findSelectOption("复制来源修订", "r114 · 曾发布");
  await chooseSelect(screen.getByLabelText("复制来源修订"), /^r114(?: ·|（|$)/);
  fireEvent.click(screen.getByRole("button", { name: "确认复制为私有草稿" }));
  await screen.findByText(/请求结果未知，请关闭并刷新列表核对/);
  fireEvent.click(screen.getByRole("button", { name: "确认复制为私有草稿" }));
  await screen.findByText(/上次写入结果未知，本次不会再次提交/);
  expect(writes).toBe(1);
});

it("权限撤销作废确认，迟到复制响应不能显示新身份的结果或重读", async () => {
  let finish: ((response: Response) => void) | undefined;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) =>
      options?.method === "POST"
        ? new Promise<Response>((resolve) => {
            finish = resolve;
          })
        : revisionResponse(url),
    ),
  );
  const reload = vi.fn(async () => undefined);
  const view = mount(reload);
  fireEvent.click(screen.getByRole("button", { name: "更多操作" }));
  fireEvent.click(screen.getByRole("menuitem", { name: "复制" }));
  await findSelectOption("复制来源修订", "r114 · 曾发布");
  await chooseSelect(screen.getByLabelText("复制来源修订"), /^r114(?: ·|（|$)/);
  fireEvent.click(screen.getByRole("button", { name: "确认复制为私有草稿" }));
  access.allowed = false;
  view.rerender(
    <MemoryRouter>
      <AgentManagementActions agent={agent} onReload={reload} />
    </MemoryRouter>,
  );
  finish?.(Response.json({ ...agent, id: "late-copy" }));
  await waitFor(() =>
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
  );
  expect(screen.queryByRole("link")).not.toBeInTheDocument();
  expect(reload).not.toHaveBeenCalled();
});

it("真实Toggle取消不发写入且保留权威状态", async () => {
  vi.stubGlobal("fetch", vi.fn());
  mount();
  const toggle = screen.getByRole("switch", { name: "风险复核启用状态" });
  expect(toggle).toBeChecked();
  toggle.focus();
  fireEvent.click(toggle);
  expect(toggle).toBeChecked();
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  await waitFor(() =>
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
  );
  expect(toggle).toBeChecked();
  expect(toggle).toHaveFocus();
  expect(fetch).not.toHaveBeenCalled();
});

it("Agent删除独立二次确认，按当前修订CAS删除，不改历史正文", async () => {
  const writes: { method?: string; body: unknown }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (_url: string, options?: RequestInit) => {
      writes.push({
        method: options?.method,
        body: JSON.parse(String(options?.body)),
      });
      return Response.json({
        ...agent,
        enabled: false,
        deleted_at: "2026-10-27T11:00:00Z",
      });
    }),
  );
  const reload = vi.fn(async () => undefined);
  mount(reload);
  fireEvent.click(screen.getByRole("button", { name: "删除Agent 风险复核" }));
  expect(writes).toHaveLength(0);
  expect(screen.getByRole("alertdialog")).toHaveTextContent("r114");
  fireEvent.change(screen.getByLabelText("删除原因"), {
    target: { value: "已确认停用此配置" },
  });
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  await waitFor(() =>
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
  );
  expect(writes).toEqual([
    {
      method: "DELETE",
      body: { expected_revision: 114, reason: "已确认停用此配置" },
    },
  ]);
  expect(reload).toHaveBeenCalledTimes(1);
});
