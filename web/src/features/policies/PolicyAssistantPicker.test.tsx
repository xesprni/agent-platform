/** 使用真实选择器验证服务端候选计数、空态及旧选择失效；不执行真实Agent。 */
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { PolicyAssistant } from "./PolicyAssistant";
import { chooseSelect } from "../../test-support/select";
vi.mock("../agents/AgentChat", () => ({ AgentChat: () => <p>协作会话</p> }));
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({ user: undefined }),
}));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
function mount() {
  render(
    <MemoryRouter>
      <PolicyAssistant
        context={{ policy_id: "policy-a" }}
        dirty={false}
        onSettled={vi.fn()}
      />
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByRole("button", { name: "选择协作 Agent" }));
}
const candidate = {
  id: "agent-a",
  name: "协作助手",
  revision: 3,
  active_revision: 2,
  enabled: true,
};
it("空候选展示配置步骤，不把全部Agent数量或旧选择当作可用", async () => {
  const fetcher = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ items: [candidate], total: 1 }))
    .mockResolvedValueOnce(Response.json({ items: [], total: 0 }));
  vi.stubGlobal("fetch", fetcher);
  mount();
  await chooseSelect("协作 Agent", "协作助手");
  expect(fetcher.mock.calls[0][0]).toContain("policy_id=policy-a");
  fireEvent.click(screen.getByRole("button", { name: "使用所选 Agent" }));
  fireEvent.click(screen.getByRole("button", { name: "选择协作 Agent" }));
  expect(await screen.findByText("暂无可用的协作 Agent")).toBeVisible();
  const dialog = within(screen.getByRole("dialog"));
  expect(dialog.getByText(/只保存草稿不会改变生效授权/)).toBeVisible();
  expect(dialog.queryByRole("combobox")).not.toBeInTheDocument();
  expect(
    dialog.queryByRole("navigation", { name: "列表分页" }),
  ).not.toBeInTheDocument();
  expect(dialog.getByRole("button", { name: "使用所选 Agent" })).toBeDisabled();
});
it("候选分页使用筛选后的总数，每页请求携带当前策略且不再次过滤草稿", async () => {
  const fetcher = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ items: [candidate], total: 26 }))
    .mockResolvedValueOnce(
      Response.json({
        items: [{ ...candidate, id: "agent-b", name: "第二页助手" }],
        total: 26,
      }),
    );
  vi.stubGlobal("fetch", fetcher);
  mount();
  const pagination = await screen.findByRole("navigation", {
    name: "列表分页",
  });
  expect(pagination).toHaveTextContent("共 26 条");
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await chooseSelect("协作 Agent", "第二页助手");
  expect(fetcher.mock.calls[1][0]).toContain(
    "offset=25&limit=25&policy_id=policy-a",
  );
  expect(screen.getByRole("button", { name: "下一页" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "使用所选 Agent" })).toBeEnabled();
});
it("读取失败显示重试，不能误报为空或允许旧选项提交", async () => {
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValue(
        Response.json(
          { error: { code: "UNAVAILABLE", message: "读取失败" } },
          { status: 503 },
        ),
      ),
  );
  mount();
  expect(await screen.findByRole("alert")).toHaveTextContent("读取失败");
  expect(screen.getByRole("button", { name: "重试" })).toBeEnabled();
  expect(screen.queryByText("暂无可用的协作 Agent")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "使用所选 Agent" })).toBeDisabled();
});
