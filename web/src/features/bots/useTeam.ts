/** 只发布同一角色和会话的完整读取。切换、卸载和刷新均取消旧请求。 */
import { useState, useEffect, useCallback, useRef } from "react";
import { BotApi, type Team, type Workspace, type History } from "./api";
import { errorMessage } from "../../api/client";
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
  const [version, setVersion] = useState(0);
  const refresh = useCallback(() => setVersion((current) => current + 1), []);
  const [data, setData] = useState<Data>();
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const saving = useRef(false);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    let timer: number | undefined;
    async function load() {
      try {
        const team = await BotApi.team(signal);
        const uid =
          team.bots.find((row) => row.uid === selection.uid)?.uid ??
          team.bots[0]?.uid ??
          "";
        const workspace = uid ? await BotApi.workspace(uid, signal) : undefined;
        const chat =
          workspace?.chats.find((c) => c.uid === selection.chat)?.uid ??
          workspace?.chats.find((c) => c.home)?.uid ??
          "home";
        const history = uid
          ? await BotApi.history(uid, chat, signal)
          : undefined;
        if (signal.aborted) return;
        setData({ uid, chat, team, workspace, history });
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
          setError(errorMessage(reason));
          setLoading(false);
        }
      }
    }
    void load();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [selection, version]);
  const select = (uid: string, chat = "home") => {
    setSelection({ uid, chat });
    setLoading(true);
    setError("");
    setData(undefined);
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
    error,
    loading,
    pending,
    retry: () => {
      setError("");
      refresh();
    },
  };
}
export type Actions = Pick<
  ReturnType<typeof useTeam>,
  "pending" | "run" | "refresh" | "select"
>;
