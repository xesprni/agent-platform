/** 持久选择只保存公开编号，重入依服务端协作资格恢复且隔离身份。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { PolicyAssistant } from "./PolicyAssistant";
import { chooseSelect } from "../../test-support/select";
import { TestStorage } from "../../test-support/storage";

const identity = vi.hoisted(() => ({ tenant_id: "tenant", id: "user-a" }));
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({ user: identity }),
}));
vi.mock("../agents/AgentChat", () => ({
  AgentChat: ({ profileId }: { profileId: string }) => (
    <p>会话所属Agent：{profileId}</p>
  ),
}));
const profile = {
  id: "profile-a",
  name: "协作助手",
  revision: 3,
  active_revision: 2,
  enabled: true,
};
function view(policyId = "policy-a") {
  return (
    <MemoryRouter>
      <PolicyAssistant
        context={{ policy_id: policyId }}
        dirty={false}
        onSettled={vi.fn()}
      />
    </MemoryRouter>
  );
}
async function choose() {
  fireEvent.click(screen.getByRole("button", { name: "选择协作 Agent" }));
  await chooseSelect("协作 Agent", "协作助手");
  fireEvent.click(screen.getByRole("button", { name: "使用所选 Agent" }));
  await screen.findByText("会话所属Agent：profile-a");
}
beforeEach(() => {
  vi.stubGlobal("localStorage", new TestStorage());
  identity.id = "user-a";
  identity.tenant_id = "tenant";
  localStorage.clear();
});
afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
});

it("重进后精确验证保存的Agent，使用当前服务端名称且不创建对话", async () => {
  const fetcher = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ items: [profile], total: 1 }))
    .mockResolvedValueOnce(
      Response.json({
        items: [{ ...profile, name: "服务端新名称" }],
        total: 1,
      }),
    );
  vi.stubGlobal("fetch", fetcher);
  const first = render(view());
  await choose();
  const saved = localStorage.getItem("agent-platform.policy-assistant");
  expect(saved).toContain("profile-a");
  expect(saved).not.toContain("协作助手");
  first.unmount();
  render(view());
  await screen.findByText("会话所属Agent：profile-a");
  expect(screen.getByText("服务端新名称")).toBeVisible();
  expect(fetcher.mock.calls[1][0]).toContain(
    "policy_id=policy-a&profile_id=profile-a&offset=0&limit=1",
  );
});

it("原Agent失去协作资格时不恢复会话或静默选择替代", async () => {
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValueOnce(Response.json({ items: [profile], total: 1 }))
      .mockResolvedValueOnce(Response.json({ items: [], total: 0 })),
  );
  const first = render(view());
  await choose();
  first.unmount();
  render(view());
  await screen.findByText("上次选择的协作 Agent 已不可用，请重新选择。");
  expect(
    screen.queryByText("会话所属Agent：profile-a"),
  ).not.toBeInTheDocument();
});

it("恢复读取失败保留重试，不能使用未验证的旧Agent", async () => {
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValueOnce(Response.json({ items: [profile], total: 1 }))
      .mockResolvedValueOnce(
        Response.json(
          { error: { code: "UNAVAILABLE", message: "暂时无法核验" } },
          { status: 503 },
        ),
      )
      .mockResolvedValueOnce(Response.json({ items: [profile], total: 1 })),
  );
  const first = render(view());
  await choose();
  first.unmount();
  render(view());
  expect(await screen.findByRole("alert")).toHaveTextContent("暂时无法核验");
  expect(
    screen.queryByText("会话所属Agent：profile-a"),
  ).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "重试" }));
  await screen.findByText("会话所属Agent：profile-a");
});

it("按租户、身份和策略隔离选择，不把其他作用域当默认Agent", async () => {
  const fetcher = vi
    .fn()
    .mockImplementation(async () =>
      Response.json({ items: [profile], total: 1 }),
    );
  vi.stubGlobal("fetch", fetcher);
  const page = render(view());
  await choose();
  identity.id = "user-b";
  page.rerender(view());
  await waitFor(() =>
    expect(
      screen.queryByText("会话所属Agent：profile-a"),
    ).not.toBeInTheDocument(),
  );
  identity.id = "user-a";
  identity.tenant_id = "other-tenant";
  page.rerender(view());
  expect(
    screen.queryByText("会话所属Agent：profile-a"),
  ).not.toBeInTheDocument();
  identity.tenant_id = "tenant";
  page.rerender(view("other-policy"));
  expect(
    screen.queryByText("会话所属Agent：profile-a"),
  ).not.toBeInTheDocument();
  expect(fetcher).toHaveBeenCalledTimes(1);
});
