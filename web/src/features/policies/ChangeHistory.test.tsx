/** 旧批准、未知决定、分页和候选更新均不能被渲染成当前有效批准。 */
import { afterEach, expect, it, vi } from "vitest";
import { act,
  cleanup,
  fireEvent,
  screen } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import { ChangeHistory } from "./ChangeHistory";
import { ApiDefaults } from "../../api/client";

const review = {
  id: "review-old",
  revision: 1,
  content_digest: "fixed-content",
  base_version: null,
  report_digest: "fixed-report",
  decision: "APPROVE",
  reason: null,
  reviewer_id: "human-reviewer",
  reviewed_at: "2026-10-23T10:00:00Z",
  matches_current_content: false,
};
function response(items = [review], total = items.length) {
  return {
    change_id: "candidate",
    policy_id: "policy",
    current_revision: 2,
    current_status: "DRAFT",
    origin: "AGENT_SCHEDULE",
    items,
    total,
  };
}
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("旧批准保持历史语义且服务端修订变化给出提示", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => Response.json(response())),
  );
  render(<ChangeHistory changeId="candidate" currentRevision={1} />);
  expect(await screen.findByText("人工批准 · r1")).toBeInTheDocument();
  expect(
    screen.getByText("历史记录，与当前内容绑定不匹配"),
  ).toBeInTheDocument();
  expect(screen.getByText(/服务端候选已更新至 r2/)).toBeInTheDocument();
  expect(screen.getByText("human-reviewer")).toBeInTheDocument();
  expect(screen.queryByText("匹配当前已保存内容")).not.toBeInTheDocument();
});

it("使用服务端分页，未知决定显示原文而不推断成功", async () => {
  const fetch = vi.fn<typeof globalThis.fetch>(async () =>
    Response.json(response([{ ...review, decision: "LEGACY_UNKNOWN" }], 31)),
  );
  vi.stubGlobal("fetch", fetch);
  render(<ChangeHistory changeId="candidate" currentRevision={2} />);
  expect(
    await screen.findByText("审核决定：LEGACY_UNKNOWN · r1"),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await screen.findByText("第 2 页");
  expect(
    fetch.mock.calls.some((call) =>
      String(call[0]).includes(
        `offset=${ApiDefaults.pageSize}&limit=${ApiDefaults.pageSize}`,
      ),
    ),
  ).toBe(true);
  expect(screen.queryByText(/人工批准 ·/)).not.toBeInTheDocument();
});

it("读取失败保留可重试入口，不渲染为暂无审核", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json(
        { error: { code: "FORBIDDEN", message: "权限不足" } },
        { status: 403 },
      ),
    ),
  );
  render(<ChangeHistory changeId="candidate" currentRevision={2} />);
  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(screen.queryByText("暂无人工审核记录")).not.toBeInTheDocument();
});

it("切换候选后忽略未配合取消的旧响应", async () => {
  let resolveOld: (response: Response) => void = () => undefined;
  const oldRequest = new Promise<Response>((resolve) => {
    resolveOld = resolve;
  });
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof globalThis.fetch>((input) =>
      String(input).includes("/changes/candidate/")
        ? oldRequest
        : Promise.resolve(
            Response.json(
              response([{ ...review, reviewer_id: "new-reviewer" }]),
            ),
          ),
    ),
  );
  const view = render(
    <ChangeHistory changeId="candidate" currentRevision={2} />,
  );
  view.rerender(<ChangeHistory changeId="new-candidate" currentRevision={2} />);
  expect(await screen.findByText("new-reviewer")).toBeInTheDocument();
  await act(async () => {
    resolveOld(Response.json(response()));
    await oldRequest;
  });
  expect(screen.getByText("new-reviewer")).toBeInTheDocument();
  expect(screen.queryByText("human-reviewer")).not.toBeInTheDocument();
});
