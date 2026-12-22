/** 会话消息按游标读取：首次只取最新页，向上按需加载，刷新只追取已知末条之后的消息。
 * 每次刷新页数有界，跨会话/权限变化取消读取并隔离迟到响应；不启动或取消Agent运行。
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { api, errorMessage } from "../../api/client";
import {
  agentMessagePageSchema,
  type AgentMessagePage,
  type ConversationMessage,
  type ReplyPreviews,
} from "./agentMessagePage";

class MessagePaging {
  static readonly pageSize = 100;
  static readonly refreshPageLimit = 3;
}
interface MessageWindow {
  items: ConversationMessage[];
  replyPreviews: ReplyPreviews;
  total: number;
  beforeCursor: string | null;
  hasEarlier: boolean;
  hasNewer: boolean;
}
interface MessageState {
  key: string;
  data?: MessageWindow;
  loading: boolean;
  loadingLatest: boolean;
  error: string;
  loadingEarlier: boolean;
  earlierError: string;
}
interface ConversationMessagesOptions {
  scopeKey: string;
  threadId: string;
  enabled: boolean;
  active?: boolean;
}
export interface ConversationMessageHistory {
  data?: MessageWindow;
  loading: boolean;
  loadingLatest: boolean;
  error: string;
  loadingEarlier: boolean;
  earlierError: string;
  reload: () => void;
  reloadAsync: () => Promise<void>;
  loadLatest: () => void;
  latestAsync: () => Promise<void>;
  loadEarlier: (beforeCommit?: () => void) => Promise<void>;
}
type ReadDirection = "latest" | "after" | "before";

function mergeMessages(
  first: ConversationMessage[],
  second: ConversationMessage[],
): ConversationMessage[] {
  return [
    ...new Map(
      [...first, ...second].map((message) => [message.id, message]),
    ).values(),
  ];
}
export function useConversationMessages({
  scopeKey,
  threadId,
  enabled,
  active = true,
}: ConversationMessagesOptions): ConversationMessageHistory {
  const key = `${scopeKey}:${threadId}:${enabled}`;
  const epoch = useRef({ key, value: 0 });
  if (epoch.current.key !== key)
    epoch.current = { key, value: epoch.current.value + 1 };
  const generation = epoch.current.value;
  const current = useRef<MessageState>({
    key,
    loading: Boolean(enabled && threadId),
    loadingLatest: Boolean(enabled && threadId),
    error: "",
    loadingEarlier: false,
    earlierError: "",
  });
  const [state, setState] = useState(current.current);
  const attached = useRef(false);
  const lastView = useRef({ key, active });
  const refreshing = useRef<AbortController>();
  const earlier = useRef<AbortController>();

  const assertCurrent = useCallback(
    (signal?: AbortSignal): void => {
      if (
        signal?.aborted ||
        !attached.current ||
        epoch.current.key !== key ||
        epoch.current.value !== generation
      )
        throw new DOMException("会话消息读取已失效", "AbortError");
    },
    [key, generation],
  );
  const commit = useCallback(
    (update: (previous: MessageState) => MessageState) => {
      if (
        !attached.current ||
        epoch.current.key !== key ||
        epoch.current.value !== generation
      )
        return;
      current.current = update(current.current);
      setState(current.current);
    },
    [key, generation],
  );
  const read = useCallback(
    async (
      direction: ReadDirection,
      cursor: string | undefined,
      signal: AbortSignal,
    ): Promise<AgentMessagePage> => {
      const query = new URLSearchParams({
        limit: String(MessagePaging.pageSize),
      });
      if (direction !== "latest" && cursor) query.set(direction, cursor);
      const page = await api.request(
        `/agent-threads/${encodeURIComponent(threadId)}/messages/page?${query}`,
        agentMessagePageSchema,
        { signal },
      );
      assertCurrent(signal);
      if (page.has_more && page.items.length === 0)
        throw new Error("消息分页缺少后续游标，请重试读取。");
      if (direction !== "after" && page.has_more && !page.before_cursor)
        throw new Error("消息分页缺少历史游标，请重试读取。");
      if (direction === "after" && page.before_cursor !== null)
        throw new Error("消息增量游标方向不一致，请重试读取。");
      if (cursor && page.items.some((message) => message.id === cursor))
        throw new Error("消息分页游标未前进，请重试读取。");
      return page;
    },
    [assertCurrent, threadId],
  );

  const refresh = useCallback(
    async (latest: boolean): Promise<void> => {
      if (
        !attached.current ||
        epoch.current.key !== key ||
        epoch.current.value !== generation ||
        !enabled ||
        !threadId
      )
        throw new DOMException("会话消息上下文已失效", "AbortError");
      refreshing.current?.abort();
      const controller = new AbortController();
      refreshing.current = controller;
      const resetWindow =
        latest || current.current.loadingLatest || !current.current.data;
      if (resetWindow) {
        earlier.current?.abort();
        earlier.current = undefined;
      }
      commit((previous) => ({
        ...previous,
        loading: true,
        loadingLatest: resetWindow,
        error: "",
        ...(resetWindow ? { loadingEarlier: false, earlierError: "" } : {}),
      }));
      try {
        let cursor = resetWindow
          ? undefined
          : current.current.data?.items.at(-1)?.id;
        for (
          let pageIndex = 0;
          pageIndex < MessagePaging.refreshPageLimit;
          pageIndex += 1
        ) {
          const direction = cursor ? "after" : "latest";
          const page = await read(direction, cursor, controller.signal);
          assertCurrent(controller.signal);
          commit((previous) => ({
            ...previous,
            data:
              direction === "latest"
                ? {
                    items: page.items,
                    replyPreviews: page.reply_previews ?? {},
                    total: page.total,
                    beforeCursor: page.before_cursor,
                    hasEarlier: page.has_more,
                    hasNewer: false,
                  }
                : {
                    items: mergeMessages(
                      previous.data?.items ?? [],
                      page.items,
                    ),
                    replyPreviews: {
                      ...previous.data?.replyPreviews,
                      ...page.reply_previews,
                    },
                    total: Math.max(page.total, previous.data?.total ?? 0),
                    beforeCursor: previous.data?.beforeCursor ?? null,
                    hasEarlier: previous.data?.hasEarlier ?? false,
                    hasNewer: page.has_more,
                  },
          }));
          if (direction === "latest" || !page.has_more) break;
          cursor = page.items.at(-1)?.id;
        }
      } catch (cause) {
        if (!controller.signal.aborted)
          commit((previous) => ({ ...previous, error: errorMessage(cause) }));
        throw cause;
      } finally {
        if (!controller.signal.aborted)
          commit((previous) => ({
            ...previous,
            loading: false,
            loadingLatest: false,
          }));
      }
    },
    [assertCurrent, commit, enabled, generation, key, read, threadId],
  );
  const reloadAsync = useCallback(() => refresh(false), [refresh]);
  const reload = useCallback(() => {
    void reloadAsync().catch(() => undefined);
  }, [reloadAsync]);
  const latestAsync = useCallback(() => refresh(true), [refresh]);
  const loadLatest = useCallback(() => {
    void latestAsync().catch(() => undefined);
  }, [latestAsync]);

  const loadEarlier = useCallback(
    async (beforeCommit?: () => void): Promise<void> => {
      const cursor = current.current.data?.beforeCursor;
      if (
        !attached.current ||
        epoch.current.key !== key ||
        epoch.current.value !== generation ||
        !enabled ||
        !cursor ||
        current.current.loadingLatest ||
        earlier.current
      )
        return;
      const controller = new AbortController();
      earlier.current = controller;
      commit((previous) => ({
        ...previous,
        loadingEarlier: true,
        earlierError: "",
      }));
      try {
        const page = await read("before", cursor, controller.signal);
        assertCurrent(controller.signal);
        beforeCommit?.();
        assertCurrent(controller.signal);
        commit((previous) => ({
          ...previous,
          data: {
            items: mergeMessages(page.items, previous.data?.items ?? []),
            replyPreviews: {
              ...page.reply_previews,
              ...previous.data?.replyPreviews,
            },
            total: Math.max(page.total, previous.data?.total ?? 0),
            beforeCursor: page.before_cursor,
            hasEarlier: page.has_more,
            hasNewer: previous.data?.hasNewer ?? false,
          },
        }));
      } catch (cause) {
        if (!controller.signal.aborted)
          commit((previous) => ({
            ...previous,
            earlierError: errorMessage(cause),
          }));
      } finally {
        if (earlier.current === controller) earlier.current = undefined;
        if (!controller.signal.aborted)
          commit((previous) => ({ ...previous, loadingEarlier: false }));
      }
    },
    [assertCurrent, commit, enabled, generation, key, read],
  );

  useEffect(() => {
    attached.current = true;
    current.current = {
      key,
      loading: Boolean(enabled && threadId),
      loadingLatest: Boolean(enabled && threadId),
      error: "",
      loadingEarlier: false,
      earlierError: "",
    };
    setState(current.current);
    if (enabled && threadId) loadLatest();
    return () => {
      attached.current = false;
      refreshing.current?.abort();
      earlier.current?.abort();
      earlier.current = undefined;
    };
  }, [key, enabled, threadId, loadLatest]);
  useEffect(() => {
    const returning =
      lastView.current.key === key && !lastView.current.active && active;
    lastView.current = { key, active };
    if (returning) loadLatest();
  }, [active, key, loadLatest]);
  const visible = state.key === key ? state : undefined;
  return {
    data:
      visible?.data ??
      (!enabled || !threadId
        ? {
            items: [],
            replyPreviews: {},
            total: 0,
            beforeCursor: null,
            hasEarlier: false,
            hasNewer: false,
          }
        : undefined),
    loading: visible?.loading ?? Boolean(enabled && threadId),
    loadingLatest: visible?.loadingLatest ?? Boolean(enabled && threadId),
    error: visible?.error ?? "",
    loadingEarlier: visible?.loadingEarlier ?? false,
    earlierError: visible?.earlierError ?? "",
    reload,
    reloadAsync,
    loadLatest,
    latestAsync,
    loadEarlier,
  };
}
