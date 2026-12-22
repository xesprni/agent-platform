/** 尾页和双向游标覆盖长会话、并发补历史及身份隔离，禁止扫描全部历史定位最新。 */
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useConversationMessages } from "./useConversationMessages";
import { api } from "../../api/client";
import { flushSync } from "react-dom";

const message = (id: string) => ({
  id,
  role: "user",
  content: id,
  run_id: "run",
  created_at: "2026-10-30T00:00:00Z",
});
const page = (
  ids: string[],
  more = false,
  cursor: string | null = null,
  total = 1200,
) => ({
  items: ids.map(message),
  total,
  has_more: more,
  before_cursor: cursor,
});
const options = {
  scopeKey: "tenant:user:agent",
  threadId: "thread",
  enabled: true,
};
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it("首次直接读取最新100条所在尾页，向上按游标补齐且不重复消息", async () => {
  const urls: URL[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      const url = new URL(input, "http://localhost");
      urls.push(url);
      if (url.searchParams.get("before") === "m1101")
        return Response.json(page(["m1001", "m1100"], true, "m1001"));
      return Response.json(page(["m1101", "m1200"], true, "m1101"));
    }),
  );
  const { result } = renderHook(() => useConversationMessages(options));
  await waitFor(() =>
    expect(result.current.data?.items.at(-1)?.id).toBe("m1200"),
  );
  expect(urls).toHaveLength(1);
  expect(urls[0].pathname).toBe("/admin/riskcenter/agent-threads/thread/messages/page");
  expect(urls[0].searchParams.get("offset")).toBeNull();
  expect(urls[0].searchParams.get("limit")).toBe("100");
  const preserveAnchor = vi.fn();
  await act(() => result.current.loadEarlier(preserveAnchor));
  expect(preserveAnchor).toHaveBeenCalledOnce();
  expect(result.current.data?.items.map((item) => item.id)).toEqual([
    "m1001",
    "m1100",
    "m1101",
    "m1200",
  ]);
  expect(result.current.data?.beforeCursor).toBe("m1001");
  expect(urls).toHaveLength(2);
});

it("刷新只读末条之后，保留已加载旧历史；连续刷新有界并明确还有更新", async () => {
  let newPages = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      const url = new URL(input, "http://localhost");
      if (url.searchParams.has("before"))
        return Response.json(page(["older"], false));
      if (url.searchParams.has("after"))
        return Response.json(page([`new${++newPages}`], true));
      return Response.json(page(["tail"], true, "tail"));
    }),
  );
  const { result } = renderHook(() => useConversationMessages(options));
  await waitFor(() => expect(result.current.loading).toBe(false));
  await act(() => result.current.loadEarlier());
  await act(() => result.current.reloadAsync());
  expect(newPages).toBe(3);
  expect(result.current.data?.items.map((item) => item.id)).toEqual([
    "older",
    "tail",
    "new1",
    "new2",
    "new3",
  ]);
  expect(result.current.data?.hasNewer).toBe(true);
  expect(result.current.data?.hasEarlier).toBe(false);
});

it("最新增量与上翻并发完成时两者都保留，重复上翻只发一次请求", async () => {
  let resolveEarlier: ((response: Response) => void) | undefined;
  const fetch = vi.fn(async (input: string) => {
    const url = new URL(input, "http://localhost");
    if (url.searchParams.has("before"))
      return new Promise<Response>((resolve) => {
        resolveEarlier = resolve;
      });
    if (url.searchParams.has("after"))
      return Response.json(page(["latest"], false));
    return Response.json(page(["middle"], true, "middle"));
  });
  vi.stubGlobal("fetch", fetch);
  const { result } = renderHook(() => useConversationMessages(options));
  await waitFor(() => expect(result.current.loading).toBe(false));
  let pending: Promise<void> | undefined;
  act(() => {
    pending = result.current.loadEarlier();
    void result.current.loadEarlier();
  });
  await act(() => result.current.reloadAsync());
  await act(async () => {
    resolveEarlier?.(Response.json(page(["earliest"], false)));
    await pending;
  });
  expect(result.current.data?.items.map((item) => item.id)).toEqual([
    "earliest",
    "middle",
    "latest",
  ]);
  expect(fetch).toHaveBeenCalledTimes(3);
});

it("切换会话及卸载隔离不服从abort的迟到页，不执行旧滚动锚点", async () => {
  let resolveOld: ((response: Response) => void) | undefined;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      const url = new URL(input, "http://localhost");
      if (url.searchParams.has("before"))
        return new Promise<Response>((resolve) => {
          resolveOld = resolve;
        });
      return Response.json(
        page(
          [url.pathname.includes("/new/") ? "new" : "old"],
          true,
          url.pathname.includes("/new/") ? "new" : "old",
        ),
      );
    }),
  );
  const { result, rerender, unmount } = renderHook(
    (value) => useConversationMessages(value),
    { initialProps: options },
  );
  await waitFor(() => expect(result.current.loading).toBe(false));
  const beforeCommit = vi.fn();
  let pending: Promise<void> | undefined;
  act(() => {
    pending = result.current.loadEarlier(beforeCommit);
  });
  rerender({ ...options, threadId: "new" });
  await waitFor(() => expect(result.current.data?.items[0].id).toBe("new"));
  await act(async () => {
    resolveOld?.(Response.json(page(["old-earlier"], false)));
    await pending;
  });
  expect(beforeCommit).not.toHaveBeenCalled();
  expect(result.current.data?.items[0].id).toBe("new");
  unmount();
});

it("读取失败保留已加载正文和历史游标，可从原游标重试", async () => {
  let fail = true;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      const url = new URL(input, "http://localhost");
      if (url.searchParams.has("before")) {
        if (fail)
          return Response.json(
            { error: { code: "UNAVAILABLE", message: "历史暂不可读" } },
            { status: 503 },
          );
        return Response.json(page(["older"], false));
      }
      return Response.json(page(["current"], true, "current"));
    }),
  );
  const { result } = renderHook(() => useConversationMessages(options));
  await waitFor(() => expect(result.current.loading).toBe(false));
  await act(() => result.current.loadEarlier());
  expect(result.current.earlierError).toContain("历史暂不可读");
  expect(result.current.data?.items[0].id).toBe("current");
  expect(result.current.data?.beforeCursor).toBe("current");
  fail = false;
  await act(() => result.current.loadEarlier());
  expect(result.current.earlierError).toBe("");
  expect(result.current.data?.items[0].id).toBe("older");
});

it("read已校验但调用方await尚未继续时切换身份，不调用旧锚点或合并旧页", async () => {
  const request = vi
    .spyOn(api, "request")
    .mockResolvedValue(page(["new"], false));
  request.mockResolvedValueOnce(page(["current"], true, "current"));
  const { result, rerender } = renderHook(
    (value) => useConversationMessages(value),
    { initialProps: options },
  );
  await waitFor(() => expect(result.current.loading).toBe(false));
  const oldReload = result.current.reloadAsync;
  let queued = false;
  const delayedPage = {
    ...page(["earlier"], true, "earlier"),
    get items() {
      if (!queued) {
        queued = true;
        queueMicrotask(() => {
          act(() =>
            flushSync(() =>
              rerender({ ...options, scopeKey: "other-identity" }),
            ),
          );
          act(() => flushSync(() => rerender(options)));
        });
      }
      return [message("earlier")];
    },
  };
  request.mockResolvedValueOnce(delayedPage);
  const anchor = vi.fn();
  await act(() => result.current.loadEarlier(anchor));
  await waitFor(() => expect(result.current.data?.items[0].id).toBe("new"));
  expect(anchor).not.toHaveBeenCalled();
  expect(result.current.data?.items.some((item) => item.id === "earlier")).toBe(
    false,
  );
  const count = request.mock.calls.length;
  await expect(oldReload()).rejects.toHaveProperty("name", "AbortError");
  expect(request).toHaveBeenCalledTimes(count);
});

it("保留视图重新进入直接读取最新尾页，不依赖旧窗口逐页追赶", async () => {
  const urls: URL[] = [];
  let latest = "old";
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      urls.push(new URL(input, "http://localhost"));
      return Response.json(page([latest], true, latest));
    }),
  );
  const { result, rerender } = renderHook(
    (value) => useConversationMessages(value),
    { initialProps: { ...options, active: true } },
  );
  await waitFor(() => expect(result.current.data?.items[0].id).toBe("old"));
  rerender({ ...options, active: false });
  latest = "most-recent";
  rerender({ ...options, active: true });
  await waitFor(() =>
    expect(result.current.data?.items[0].id).toBe("most-recent"),
  );
  expect(urls).toHaveLength(2);
  expect(urls[1].searchParams.has("after")).toBe(false);
  expect(urls[1].searchParams.has("before")).toBe(false);
});

it("撤销读取权限立即隐藏旧页，错误游标响应不会推进或丢弃原消息", async () => {
  const request = vi
    .spyOn(api, "request")
    .mockResolvedValue(page(["current"], true, "current"));
  const { result, rerender } = renderHook(
    (value) => useConversationMessages(value),
    { initialProps: options },
  );
  await waitFor(() => expect(result.current.loading).toBe(false));
  await act(() => result.current.loadEarlier());
  expect(result.current.earlierError).toContain("游标未前进");
  expect(result.current.data?.items[0].id).toBe("current");
  rerender({ ...options, enabled: false });
  expect(result.current.data?.items).toEqual([]);
  expect(request).toHaveBeenCalledTimes(2);
});

it("跳最新尚未完成时禁止旧游标上翻，并保持刷新仍以尾页为目标", async () => {
  let resolveLatest: ((value: Response) => void) | undefined;
  let latestReads = 0;
  const urls: URL[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      const url = new URL(input, "http://localhost");
      urls.push(url);
      if (++latestReads > 1)
        return new Promise<Response>((resolve) => {
          resolveLatest = resolve;
        });
      return Response.json(page(["old"], true, "old"));
    }),
  );
  const { result } = renderHook(() => useConversationMessages(options));
  await waitFor(() => expect(result.current.loading).toBe(false));
  act(() => result.current.loadLatest());
  expect(result.current.loadingLatest).toBe(true);
  await act(() => result.current.loadEarlier());
  expect(urls).toHaveLength(2);
  act(() => result.current.reload());
  expect(urls).toHaveLength(3);
  expect(urls[2].searchParams.has("after")).toBe(false);
  await act(async () => {
    resolveLatest?.(Response.json(page(["latest"], true, "latest")));
  });
  await waitFor(() => expect(result.current.loadingLatest).toBe(false));
  expect(result.current.data?.items[0].id).toBe("latest");
});
