/** 每个登录身份独立持有权威快照；其他标签只通知修订，正文重新从服务端读取。 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, errorMessage } from "../api/client";
import { readAccountTheme, writeAccountTheme } from "./accountThemeApi";
import {
  ThemeDefaults,
  type ThemeController,
  type ThemePreferences,
  type ThemeStatus,
  type UserThemeView,
} from "./preferences";

type AccountThemeState = UserThemeView & { status: ThemeStatus; error: string };
const initial: AccountThemeState = {
  preferences: ThemeDefaults.preferences,
  revision: 0,
  status: "loading",
  error: "",
};

/** 宿主按账号 key 挂载；卸载取消请求，迟到回执不能改变新会话或广播保存结果。 */
export function useAccountTheme(accountKey: string): ThemeController {
  const [state, setState] = useState(initial);
  const active = useRef<AbortController | null>(null);
  const channel = useRef<BroadcastChannel | null>(null);
  const [notifiedRevision, setNotifiedRevision] = useState(0);

  const reload = useCallback(() => {
    if (active.current) return;
    const request = new AbortController();
    active.current = request;
    setState((old) => ({ ...old, status: "loading", error: "" }));
    async function read() {
      try {
        const view = await readAccountTheme(request.signal);
        if (!request.signal.aborted)
          setState({ ...view, status: "ready", error: "" });
      } catch (cause) {
        if (!request.signal.aborted)
          setState((old) => ({
            ...old,
            status: "error",
            error: errorMessage(cause),
          }));
      } finally {
        if (active.current === request) active.current = null;
      }
    }
    void read();
  }, []);

  useEffect(() => {
    reload();
    if (typeof BroadcastChannel === "function") {
      channel.current = new BroadcastChannel(
        `agent-platform:theme:${accountKey}`,
      );
      channel.current.onmessage = (event: MessageEvent<unknown>) => {
        const revision = event.data;
        if (typeof revision === "number" && Number.isSafeInteger(revision))
          setNotifiedRevision((last) => Math.max(last, revision));
      };
    }
    return () => {
      active.current?.abort();
      active.current = null;
      channel.current?.close();
      channel.current = null;
    };
  }, [accountKey, reload]);

  useEffect(() => {
    // 保存、显式冲突处理及初始读取优先，通知不会覆盖进行中的操作。
    if (state.status === "ready" && notifiedRevision > state.revision) {
      setNotifiedRevision(0);
      reload();
    }
  }, [notifiedRevision, state.status, state.revision, reload]);

  const savePreferences = useCallback(
    async (
      value: ThemePreferences,
      expectedRevision = state.revision,
    ): Promise<boolean> => {
      if (state.status !== "ready" || active.current) return false;
      const request = new AbortController();
      active.current = request;
      setState((old) => ({ ...old, status: "saving", error: "" }));
      try {
        const view = await writeAccountTheme(
          { expected_revision: expectedRevision, preferences: value },
          request.signal,
        );
        if (request.signal.aborted) return false;
        setState({ ...view, status: "ready", error: "" });
        try {
          channel.current?.postMessage(view.revision);
        } catch {
          /* 通知失败不影响服务端已确认的保存，其他标签下次读取时恢复。 */
        }
        return true;
      } catch (cause) {
        if (!request.signal.aborted) {
          const conflict =
            cause instanceof ApiError &&
            cause.code === "THEME_REVISION_CONFLICT";
          setState((old) => ({
            ...old,
            status: conflict ? "conflict" : "error",
            error: errorMessage(cause),
          }));
        }
        return false;
      } finally {
        if (active.current === request) active.current = null;
      }
    },
    [state.status, state.revision],
  );
  return useMemo(
    () => ({ ...state, savePreferences, reload }),
    [state, savePreferences, reload],
  );
}
