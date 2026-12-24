/** 只发布同一角色和会话的完整读取。切换、卸载和刷新均取消旧请求。 */
import { useState, useEffect, useCallback, useRef } from "react";
import { BotApi, type Team, type Workspace, type History } from "./api";
import { ApiError, errorMessage } from "../../api/client";
type Data = {
  team: Team;
  uid: string;
  chat: string;
  workspace?: Workspace;
  history?: History;
};
type Selection = { uid: string; chat: string };
class Refresh {
  static readonly activeMs = 1800;
  static readonly idleMs = 15000;
  static readonly stopCodes = new Set([401, 403, 404]);
  // 瞬态错误先指数退避，达到上限后维持低频探测，成功即恢复正常节拍。
  static readonly backoffMs = [3000, 6000, 12000, 24000, 48000, 60000];
  static readonly running = new Set([
    "QUEUED",
    "RUNNING",
    "RETRY_WAIT",
    "RECOVERY_PENDING",
  ]);
}
export function useTeam() {
  const [selection, setSelection] = useState<Selection>({
    uid: "",
    chat: "home",
  });
  const displayed = useRef("");
  const [version, setVersion] = useState(0);
  const refresh = useCallback(() => setVersion((current) => current + 1), []);
  const [data, setData] = useState<Data>();
  const [error, setError] = useState("");
  const [loadError, failLoad] = useState("");
  const [pending, setPending] = useState(false);
  const saving = useRef(false);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    let timer: number | undefined;
    let reading = false;
    let stopped = false;
    let failures = 0;
    async function load() {
      if (signal.aborted || stopped || reading || document.hidden) return;
      window.clearTimeout(timer);
      reading = true;
      try {
        const team = await BotApi.team(signal);
        const uid =
          team.bots.find(
            (row) => row.uid === (selection.uid || displayed.current),
          )?.uid ??
          team.bots[0]?.uid ??
          "";
        const workspace = uid ? await BotApi.workspace(uid, signal) : undefined;
        const chat =
          uid === selection.uid && selection.chat !== "home"
            ? selection.chat
            : (workspace?.chats.find((c) => c.home)?.uid ?? "home");
        const history = uid
          ? await BotApi.history(uid, chat, signal)
          : undefined;
        if (signal.aborted) return;
        failures = 0;
        displayed.current = uid;
        failLoad("");
        // 任务始终可以按精确编号打开会话，即使它已经移出最近窗口。
        const visible =
          workspace &&
          history &&
          !workspace.chats.some((c) => c.uid === history.chat.uid)
            ? { ...workspace, chats: [...workspace.chats, history.chat] }
            : workspace;
        setData({ uid, chat, team, workspace: visible, history });
        setLoading(false);
        const active =
          Refresh.running.has(history?.turns.at(-1)?.status ?? "") ||
          history?.messages.some((m) => m.pending);
        timer = window.setTimeout(
          () => {
            if (!signal.aborted) void load();
          },
          active ? Refresh.activeMs : Refresh.idleMs,
        );
      } catch (reason) {
        if (!signal.aborted) {
          failLoad(errorMessage(reason));
          setLoading(false);
          stopped =
            reason instanceof ApiError && Refresh.stopCodes.has(reason.status);
          if (!stopped) {
            const delay = Refresh.backoffMs[failures];
            failures = Math.min(failures + 1, Refresh.backoffMs.length - 1);
            timer = window.setTimeout(() => void load(), delay);
          }
        }
      } finally {
        reading = false;
      }
    }
    function visibility() {
      if (document.hidden) window.clearTimeout(timer);
      else void load();
    }
    document.addEventListener("visibilitychange", visibility);
    void load();
    return () => {
      document.removeEventListener("visibilitychange", visibility);
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [selection, version]);
  const select = (uid: string, chat = "home") => {
    setSelection({ uid, chat });
    setLoading(true);
    setError("");
    failLoad("");
  };
  async function run(action: () => Promise<unknown>) {
    if (saving.current) return false;
    saving.current = true;
    setPending(true);
    setError("");
    try {
      await action();
      refresh();
      return true;
    } catch (reason) {
      setError(errorMessage(reason));
      return false;
    } finally {
      saving.current = false;
      setPending(false);
    }
  }
  const bot = data?.team.bots.find((row) => row.uid === data.uid);
  return {
    data,
    bot,
    select,
    refresh,
    run,
    error: error || loadError,
    loading,
    pending: pending || loading,
    retry: () => {
      setError("");
      refresh();
    },
  };
}
export type Actions = Pick<
  ReturnType<typeof useTeam>,
  "pending" | "loading" | "run" | "refresh" | "select"
>;
