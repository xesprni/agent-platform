/** 真实执行差异不可比时，兜底相同仍不冒充回放通过。 */
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { ReplayComparison } from "./ReplayComparison";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("失败回放与原兜底相同仍显示失败和不可比较", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      expect(url).toBe("/admin/riskcenter/replays/replay-a");
      return Response.json({
        run_id: "replay-a",
        source_run_id: "source-a",
        status: "FAILED",
        result: null,
        source_result: null,
        effective_result: { decision: "REVIEW" },
        source_effective_result: { decision: "REVIEW" },
        result_source: "FALLBACK",
        source_result_source: "FALLBACK",
        behavior_changed: null,
        effective_result_changed: false,
      });
    }),
  );
  render(
    <MemoryRouter>
      <ReplayComparison runId="replay-a" />
    </MemoryRouter>,
  );
  expect(await screen.findByText("失败")).toBeInTheDocument();
  expect(screen.getAllByText("兜底结果")).toHaveLength(2);
  expect(screen.getByText("不可比较（双方须执行成功）")).toBeInTheDocument();
  expect(screen.getByText("一致")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "source-a" })).toHaveAttribute(
    "href",
    "/runs/source-a",
  );
  expect(screen.queryByText("成功")).not.toBeInTheDocument();
});
