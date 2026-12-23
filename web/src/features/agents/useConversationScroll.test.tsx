/** 验证真实内部滚动区：异步恢复追随最新，主动读历史不抢位，隐藏资源可回收。 */
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useConversationScroll } from "./useConversationScroll";

const frames = new Map<number, FrameRequestCallback>();
let frameId = 0;
class TestResizeObserver {
  static instances: TestResizeObserver[] = [];
  observed: Element[] = [];
  disconnect = vi.fn();
  constructor(private readonly callback: ResizeObserverCallback) {
    TestResizeObserver.instances.push(this);
  }
  observe(target: Element) {
    this.observed.push(target);
  }
  unobserve() {
    /* 测试只需验证整体释放。 */
  }
  notify() {
    this.callback([], this);
  }
}
function flushFrames() {
  act(() => {
    const pending = [...frames.values()];
    frames.clear();
    pending.forEach((callback) => callback(0));
  });
}
function Conversation({
  scope = "thread-1",
  active = true,
  height = 100,
  version = "empty",
  anchorOffset,
  liveOffset,
}: {
  scope?: string;
  active?: boolean;
  height?: number;
  version?: string;
  anchorOffset?: number;
  liveOffset?: number;
}) {
  const { viewportRef, contentRef, preparePrepend } = useConversationScroll({
    scopeKey: scope,
    active,
    contentVersion: version,
  });
  return (
    <div data-testid="outer">
      <div
        data-testid="viewport"
        ref={viewportRef}
        data-viewport-height="200"
        data-content-height={height}
      >
        <div ref={contentRef}>
          <button onClick={preparePrepend}>测试加载更早消息</button>
          {anchorOffset === undefined ? null : (
            <article data-message-id="anchor" data-offset={anchorOffset}>
              正在阅读的消息
            </article>
          )}
          {liveOffset === undefined ? null : (
            <section
              data-conversation-scroll-anchor="running"
              data-offset={liveOffset}
            >
              当前运行过程及流式回复
            </section>
          )}
          持久消息及运行事件 {version}
        </div>
      </div>
    </div>
  );
}
beforeEach(() => {
  frames.clear();
  TestResizeObserver.instances = [];
  vi.stubGlobal("ResizeObserver", TestResizeObserver);
  vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
    frames.set(++frameId, callback);
    return frameId;
  });
  vi.stubGlobal("cancelAnimationFrame", (id: number) => frames.delete(id));
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockImplementation(
    function (this: HTMLElement) {
      return Number(this.dataset.viewportHeight ?? 0);
    },
  );
  vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockImplementation(
    function (this: HTMLElement) {
      return Number(this.dataset.contentHeight ?? 0);
    },
  );
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("首次异步持久消息及活动运行恢复后定位最新，只滚动消息容器", () => {
  const pageScroll = vi.spyOn(window, "scrollTo");
  const { rerender } = render(<Conversation />);
  const viewport = screen.getByTestId("viewport");
  const outer = screen.getByTestId("outer");
  outer.scrollTop = 51;
  expect(viewport.scrollTop).toBe(0);
  rerender(<Conversation height={1200} version="persisted:m1" />);
  flushFrames();
  expect(viewport.scrollTop).toBe(1000);
  rerender(<Conversation height={1600} version="run:r1:event:4" />);
  flushFrames();
  expect(viewport.scrollTop).toBe(1400);
  expect(outer.scrollTop).toBe(51);
  expect(pageScroll).not.toHaveBeenCalled();
  expect(TestResizeObserver.instances[0].observed).toHaveLength(2);
});

it("主动上翻时新消息及延迟布局都不抢滚动，回到底部后恢复追随", () => {
  const { rerender } = render(
    <Conversation height={1200} version="persisted" />,
  );
  flushFrames();
  const viewport = screen.getByTestId("viewport");
  viewport.scrollTop = 300;
  fireEvent.scroll(viewport);
  rerender(<Conversation height={1800} version="delta:2" />);
  TestResizeObserver.instances[0].notify();
  flushFrames();
  expect(viewport.scrollTop).toBe(300);
  viewport.scrollTop = 1600;
  fireEvent.scroll(viewport);
  rerender(<Conversation height={2000} version="delta:2" />);
  TestResizeObserver.instances[0].notify();
  flushFrames();
  expect(viewport.scrollTop).toBe(1800);
});

it("隐藏后重进及切换会话重置定位，旧观察者/待执行帧不影响新会话", () => {
  const { rerender, unmount } = render(<Conversation height={1200} />);
  const viewport = screen.getByTestId("viewport");
  const oldObserver = TestResizeObserver.instances[0];
  viewport.scrollTop = 200;
  fireEvent.scroll(viewport);
  rerender(<Conversation active={false} height={1600} />);
  expect(oldObserver.disconnect).toHaveBeenCalledOnce();
  expect(frames.size).toBe(0);
  oldObserver.notify();
  flushFrames();
  expect(viewport.scrollTop).toBe(200);
  rerender(<Conversation active height={1600} />);
  expect(viewport.scrollTop).toBe(1400);
  rerender(<Conversation scope="thread-2" height={800} />);
  expect(viewport.scrollTop).toBe(600);
  oldObserver.notify();
  flushFrames();
  expect(viewport.scrollTop).toBe(600);
  unmount();
  expect(
    TestResizeObserver.instances.at(-1)?.disconnect,
  ).toHaveBeenCalledOnce();
  expect(frames.size).toBe(0);
});

it("上翻意图先于同帧流式尺寸更新生效", () => {
  const { rerender } = render(<Conversation height={1200} />);
  flushFrames();
  const viewport = screen.getByTestId("viewport");
  rerender(<Conversation height={1600} version="delta:3" />);
  fireEvent.wheel(viewport, { deltaY: -100 });
  flushFrames();
  expect(viewport.scrollTop).toBe(1000);
});

it.each([false, true])(
  "补历史保持可见消息锚点，末尾同时增长或浏览器已锚定=%s也不重复偏移",
  (browserAnchored) => {
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(
      function (this: HTMLElement) {
        const top = this.dataset.messageId
          ? Number(this.dataset.offset) -
            (this.closest<HTMLElement>("[data-testid=viewport]")?.scrollTop ??
              0)
          : 0;
        return {
          top,
          bottom: top + 100,
          left: 0,
          right: 200,
          width: 200,
          height: 100,
          x: 0,
          y: top,
          toJSON: () => ({}),
        };
      },
    );
    const { rerender } = render(
      <Conversation height={1200} anchorOffset={100} />,
    );
    flushFrames();
    const viewport = screen.getByTestId("viewport");
    viewport.scrollTop = 100;
    fireEvent.scroll(viewport);
    fireEvent.click(screen.getByRole("button", { name: "测试加载更早消息" }));
    // 前插500px、末尾同时新增300px；仅补偿前插，不能误把末尾增长算入阅读位置。
    if (browserAnchored) viewport.scrollTop = 600;
    rerender(
      <Conversation height={2000} anchorOffset={600} version="earlier:1" />,
    );
    flushFrames();
    expect(viewport.scrollTop).toBe(600);
    rerender(
      <Conversation height={2400} anchorOffset={600} version="delta:4" />,
    );
    flushFrames();
    expect(viewport.scrollTop).toBe(600);
  },
);

it("提交历史页时已滚到运行过程，末尾流式增长不被误算为前插补偿", () => {
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(
    function (this: HTMLElement) {
      const top = this.dataset.offset
        ? Number(this.dataset.offset) -
          (this.closest<HTMLElement>("[data-testid=viewport]")?.scrollTop ?? 0)
        : 0;
      return {
        top,
        bottom: top + 400,
        left: 0,
        right: 200,
        width: 200,
        height: 400,
        x: 0,
        y: top,
        toJSON: () => ({}),
      };
    },
  );
  const { rerender } = render(
    <Conversation height={1400} anchorOffset={100} liveOffset={900} />,
  );
  flushFrames();
  const viewport = screen.getByTestId("viewport");
  viewport.scrollTop = 1000;
  fireEvent.scroll(viewport);
  fireEvent.click(screen.getByRole("button", { name: "测试加载更早消息" }));
  rerender(
    <Conversation
      height={2200}
      anchorOffset={600}
      liveOffset={1400}
      version="earlier:2"
    />,
  );
  flushFrames();
  expect(viewport.scrollTop).toBe(1500);
});

it("千条历史锚点以对数次布局读取定位，前插变高后保留可见位置", () => {
  const { rerender } = render(<Conversation height={24000} />);
  const viewport = screen.getByTestId("viewport");
  const list = viewport.firstElementChild;
  if (!list) throw new Error("缺少消息容器");
  let reads = 0;
  let delta = 0;
  for (let index = 0; index < 1024; index++) {
    const item = document.createElement("article");
    item.dataset.messageId = String(index);
    item.getBoundingClientRect = () => {
      reads++;
      return new DOMRect(0, (index - 800) * 20 + delta, 100, 20);
    };
    list.append(item);
  }
  viewport.scrollTop = 16000;
  fireEvent.click(screen.getByRole("button", { name: "测试加载更早消息" }));
  expect(reads).toBeLessThanOrEqual(12);
  delta = 240;
  rerender(<Conversation height={24500} version="prepend" />);
  flushFrames();
  expect(viewport.scrollTop).toBe(16240);
});
