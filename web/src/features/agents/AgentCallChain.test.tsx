/** 当前整理阶段可读且可停止；耗时刷新不驱动网络请求，不播报逐秒变化。 */
import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { OverlayActivityScope } from "../../components/overlay/ModalSurface";
import { AgentCallChain } from "./AgentCallChain";
import { AgentCompactionTiming } from "./AgentCompactionTiming";
import { projectCallChain } from "./callChain";
import type { AgentEvent } from "./types";

const started: AgentEvent = {
  id: "1",
  sequence: 1,
  type: "context.compaction.started",
  created_at: "2026-10-30T00:00:00Z",
  payload: {
    compaction_id: "secret-fingerprint",
    phase: "summarizing",
    completed_requests: 1,
    max_requests: 3,
    elapsed_seconds: 0,
    before_estimated_tokens: 123456,
    prompt: "秘密提示词",
  },
};
afterEach(() => vi.useRealTimers());

describe("调用链整理展示", () => {
  it("显示阶段与有界摘要请求数，耗时更新但不公开内部证据", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(started.created_at ?? ""));
    const { container, rerender } = render(
      <AgentCallChain chain={projectCallChain([started])} />,
    );
    expect(screen.getByRole("status")).toHaveTextContent("生成上下文摘要");
    expect(
      screen.getAllByText("摘要请求 1 次，最多 3 次").length,
    ).toBeGreaterThan(0);
    expect(screen.getByText("耗时 0 秒")).toHaveAttribute("aria-live", "off");
    act(() => vi.advanceTimersByTime(65000));
    expect(screen.getByText("耗时 1 分 5 秒")).toBeInTheDocument();
    expect(container).not.toHaveTextContent("secret-fingerprint");
    expect(container).not.toHaveTextContent("秘密提示词");
    expect(container).not.toHaveTextContent("123456");
    rerender(
      <AgentCallChain chain={projectCallChain([started], "CANCELLED")} />,
    );
    expect(screen.getByRole("status")).toHaveTextContent("运行已取消");
    expect(
      container.querySelector(".agent-call-chain__icon--running"),
    ).toBeNull();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("保留视图离页时释放进度计时器，回到页面恢复耗时显示", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(started.created_at ?? ""));
    const current = projectCallChain([started]).current;
    if (!current) throw new Error("测试缺少当前整理周期");
    const { rerender, unmount } = render(
      <OverlayActivityScope active>
        <AgentCompactionTiming current={current} />
      </OverlayActivityScope>,
    );
    expect(vi.getTimerCount()).toBe(1);
    rerender(
      <OverlayActivityScope active={false}>
        <AgentCompactionTiming current={current} />
      </OverlayActivityScope>,
    );
    expect(vi.getTimerCount()).toBe(0);
    act(() => vi.advanceTimersByTime(10000));
    rerender(
      <OverlayActivityScope active>
        <AgentCompactionTiming current={current} />
      </OverlayActivityScope>,
    );
    act(() => vi.advanceTimersByTime(1000));
    expect(screen.getByText("耗时 11 秒")).toBeInTheDocument();
    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });
});
