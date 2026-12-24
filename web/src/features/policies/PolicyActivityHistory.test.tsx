/** 审计按需读取；回滚原因、未知事件及分页不从当前策略状态推断。 */
import { afterEach, expect, it, vi } from "vitest";
import { act,
  cleanup,
  fireEvent,
  screen } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import { PolicyActivityHistory } from "./PolicyActivityHistory";
import { ApiDefaults } from "../../api/client";
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("展开后才读取策略限定审计并展示真实回滚原因", async () => {
  const fetch = vi.fn<typeof globalThis.fetch>(async () =>
    Response.json({
      items: [
        {
          id: "audit",
          actor_id: "operator",
          action: "policy.rollback",
          resource_id: "policy",
          payload: { target_version: 1, reason: "恢复合成测试基础版本" },
          created_at: "2026-10-23T10:00:00Z",
        },
      ],
      total: 1,
    }),
  );
  vi.stubGlobal("fetch", fetch);
  render(<PolicyActivityHistory policyId="policy" />);
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "查看发布与回滚记录" }));
  expect(
    await screen.findByText("操作原因：恢复合成测试基础版本"),
  ).toBeInTheDocument();
  expect(screen.getByText("operator")).toBeInTheDocument();
  expect(fetch.mock.calls[0]?.[0]).toBe(
    `/admin/platform/audits?resource_id=policy&offset=0&limit=${ApiDefaults.pageSize}`,
  );
  fireEvent.click(screen.getByRole("button", { name: "收起操作记录" }));
  expect(screen.queryByText("operator")).not.toBeInTheDocument();
});

it("未知事件显示原动作不伪装成发布成功", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({
        items: [
          {
            id: "audit",
            actor_id: "actor",
            action: "policy.legacy",
            resource_id: "policy",
            payload: {},
            created_at: "2026-10-23T10:00:00Z",
          },
        ],
        total: 1,
      }),
    ),
  );
  render(<PolicyActivityHistory policyId="policy" />);
  fireEvent.click(screen.getByRole("button", { name: "查看发布与回滚记录" }));
  expect(await screen.findByText("policy.legacy")).toBeInTheDocument();
  expect(screen.queryByText("发布版本")).not.toBeInTheDocument();
});

it("切换策略时重置分页且不显示迟到的旧策略记录", async () => {
  let resolveOld: (response: Response) => void = () => undefined;
  const oldRequest = new Promise<Response>((resolve) => {
    resolveOld = resolve;
  });
  const fetch = vi.fn<typeof globalThis.fetch>((input) => {
    const url = String(input);
    return url.includes("resource_id=old-policy") &&
      url.includes(`offset=${ApiDefaults.pageSize}`)
      ? oldRequest
      : Promise.resolve(Response.json({ items: [], total: 31 }));
  });
  vi.stubGlobal("fetch", fetch);
  const view = render(<PolicyActivityHistory policyId="old-policy" />);
  fireEvent.click(screen.getByRole("button", { name: "查看发布与回滚记录" }));
  fireEvent.click(await screen.findByRole("button", { name: "下一页" }));
  expect(
    fetch.mock.calls.some(([input]) =>
      String(input).includes(
        `resource_id=old-policy&offset=${ApiDefaults.pageSize}`,
      ),
    ),
  ).toBe(true);
  view.rerender(<PolicyActivityHistory policyId="new-policy" />);
  expect(await screen.findByText("第 1 页")).toBeInTheDocument();
  expect(
    fetch.mock.calls.some(([input]) =>
      String(input).includes("resource_id=new-policy&offset=0"),
    ),
  ).toBe(true);
  await act(async () => {
    resolveOld(
      Response.json({
        items: [
          {
            id: "old-event",
            actor_id: "old-actor",
            action: "policy.rollback",
            resource_id: "old-policy",
            payload: {},
            created_at: "2026-10-23T10:00:00Z",
          },
        ],
        total: 31,
      }),
    );
    await oldRequest;
  });
  expect(screen.queryByText("old-actor")).not.toBeInTheDocument();
  expect(screen.getByText("第 1 页")).toBeInTheDocument();
});
