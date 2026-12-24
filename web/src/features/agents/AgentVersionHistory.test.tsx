/** 历史列表分页由后端完成，不能用最近100项冒充总历史。 */
import { ApiDefaults } from "../../api/client";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup,
  fireEvent,
  screen,
  within } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import { AgentVersionHistory } from "./AgentVersionHistory";
import { OverlayActivityScope } from "../../components/ui";
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    can: () => true,
    user: { id: "user", tenant_id: "tenant" },
  }),
}));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("单项配置在独立阅读层打开，关闭回到原记录且不额外请求", async () => {
  const fetcher = vi.fn(async () =>
    Response.json({
      items: [
        {
          revision: 2,
          digest: "second-revision-digest",
          published: false,
          config: { instructions: "第二版正文" },
        },
        {
          revision: 1,
          digest: "first-revision-digest",
          published: true,
          config: { instructions: "第一版正文" },
        },
      ],
      total: 2,
    }),
  );
  vi.stubGlobal("fetch", fetcher);
  render(<AgentVersionHistory profileId="profile" activeRevision={1} />);
  await screen.findByText("r2");
  const trigger = screen.getAllByRole("button", { name: "查看配置" })[0];
  trigger.focus();
  fireEvent.click(trigger);
  const detail = screen.getByRole("dialog", { name: "修订 2 原始配置" });
  expect(
    within(detail).getByText("内容摘要").nextElementSibling,
  ).toHaveTextContent("second-revision-digest");
  expect(
    within(detail).queryByText("first-revision-digest"),
  ).not.toBeInTheDocument();
  expect(fetcher).toHaveBeenCalledTimes(1);
  fireEvent.click(within(detail).getByRole("button", { name: "关闭侧栏" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(trigger).toHaveFocus();
  expect(screen.getByText("当前生效")).toBeInTheDocument();
  expect(fetcher).toHaveBeenCalledTimes(1);
});

it("保留页签停用时隐藏阅读层并释放模态资源，恢复仍是同一修订", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({
        items: [{ revision: 3, digest: "fixed-third-digest", published: true }],
        total: 1,
      }),
    ),
  );
  const view = render(
    <OverlayActivityScope active>
      <AgentVersionHistory profileId="profile" activeRevision={3} />
    </OverlayActivityScope>,
  );
  await screen.findByText("r3");
  fireEvent.click(screen.getByRole("button", { name: "查看配置" }));
  const detail = screen.getByRole("dialog", { name: "修订 3 原始配置" });
  expect(document.body.style.overflow).toBe("hidden");
  view.rerender(
    <OverlayActivityScope active={false}>
      <AgentVersionHistory profileId="profile" activeRevision={3} />
    </OverlayActivityScope>,
  );
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(document.body.style.overflow).not.toBe("hidden");
  view.rerender(
    <OverlayActivityScope active>
      <AgentVersionHistory profileId="profile" activeRevision={3} />
    </OverlayActivityScope>,
  );
  expect(screen.getByRole("dialog", { name: "修订 3 原始配置" })).toBe(detail);
});
it("按真实total分页读取历史，切页保持生效状态独立显示", async () => {
  const paths: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      paths.push(String(url));
      const revision = String(url).includes(`offset=${ApiDefaults.pageSize}`)
        ? 83
        : 114;
      return Response.json({
        items: [{ revision, digest: "fixed-digest", published: true }],
        total: 114,
      });
    }),
  );
  render(<AgentVersionHistory profileId="profile" activeRevision={83} />);
  await screen.findByText("r114");
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await screen.findByText("r83");
  expect(screen.getByText("当前生效")).toBeInTheDocument();
  expect(paths).toContain(
    `/admin/platform/agents/profile/versions?offset=${ApiDefaults.pageSize}&limit=${ApiDefaults.pageSize}`,
  );
});
