/** 已选项存在时复用目录，跨页/深链选项保持精确编号查询。 */
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PolicyFilter } from "./PolicyFilter";
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it("本页已选策略不发详情查询，切到缺失项仅单查一次", async () => {
  const fetch = vi.fn(async (url: string) =>
    Response.json(
      url.endsWith("/b")
        ? { id: "b", name: "跨页策略" }
        : { items: [{ id: "a", name: "本页策略" }], total: 1 },
    ),
  );
  vi.stubGlobal("fetch", fetch);
  const view = render(<PolicyFilter value="a" onChange={vi.fn()} />);
  await screen.findByText("本页策略");
  expect(fetch).toHaveBeenCalledOnce();
  view.rerender(<PolicyFilter value="b" onChange={vi.fn()} />);
  await waitFor(() => expect(screen.getByText("跨页策略")).toBeVisible());
  expect(fetch).toHaveBeenCalledTimes(2);
});
