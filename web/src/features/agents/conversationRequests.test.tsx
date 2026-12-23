/** 只在打开辅助入口时加载目录，已有发布指针直接读取固定修订。 */
import {
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useConversationTarget } from "./useConversationTarget";
import { AgentConversationSettings } from "./AgentConversationSettings";
import { ThreadProfileRevision } from "./ThreadProfileRevision";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it("使用已有发布指针只读取一次修订，明确未发布不查询", async () => {
  const fetch = vi.fn(async () =>
    Response.json({
      revision: 2,
      published: true,
      config: { prompt: { input_mode: "text" }, memory: { enabled: false } },
    }),
  );
  vi.stubGlobal("fetch", fetch);
  const { result, rerender } = renderHook<
    ReturnType<typeof useConversationTarget>,
    number | null
  >(
    (publishedRevision: number | null) =>
      useConversationTarget({
        profileId: "agent",
        scopeKey: "owner",
        threadId: "",
        revision: 3,
        debug: false,
        publishedRevision,
      }),
    { initialProps: 2 },
  );
  await waitFor(() => expect(result.current.target?.revision).toBe(2));
  rerender(null);
  await waitFor(() => expect(result.current.error).toContain("尚未发布"));
  expect(fetch).toHaveBeenCalledOnce();
});
it("会话设置和采用弹窗均未打开时不读修订目录", async () => {
  const fetch = vi.fn(async () => Response.json({ items: [], total: 0 }));
  vi.stubGlobal("fetch", fetch);
  render(
    <AgentConversationSettings
      profileRevision={1}
      activitySummary="空闲"
      messageDirty={false}
      settingsDirty={false}
      contextKey="thread"
    >
      <ThreadProfileRevision
        threadId="thread"
        profileId="agent"
        current={1}
        busy={false}
        canExecute
        onAdopt={vi.fn()}
      />
    </AgentConversationSettings>,
  );
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "会话与设置" }));
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "会话配置：固定 r1" }));
  await waitFor(() => expect(fetch).toHaveBeenCalledOnce());
});
