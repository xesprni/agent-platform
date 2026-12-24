/** 历史记录列数和未知格式的跨列展示均跟随调试视图。 */
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { DebugModeProvider } from "../../components/DebugMode";
import { PolicyVersionHistory } from "./PolicyVersionHistory";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it.each([true, false])(
  "调试开关为 %s 时版本记录表标题、内容与跨列一致",
  async (enabled) => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        Response.json({
          total: 2,
          items: [
            {
              id: "first",
              version: 1,
              created_at: "2026-12-24T00:00:00",
              content_digest: "a".repeat(64),
            },
            { unknown: true },
          ],
        }),
      ),
    );
    render(
      <MemoryRouter>
        <DebugModeProvider initial={enabled}>
          <PolicyVersionHistory policyId="policy" activeVersion={1} />
        </DebugModeProvider>
      </MemoryRouter>,
    );
    await screen.findByText("当前生效");
    const rows = screen.getAllByRole("row");
    const count = enabled ? 4 : 3;
    expect(within(rows[0]).getAllByRole("columnheader")).toHaveLength(count);
    expect(within(rows[1]).getAllByRole("cell")).toHaveLength(count);
    expect(within(rows[2]).getByRole("cell")).toHaveAttribute(
      "colspan",
      String(count),
    );
  },
);
