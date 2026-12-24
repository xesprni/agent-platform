/** 仅保留当前弹窗的单次登录。创建响应迟到时仍用返回的 ID 取消，写入断流不重发。 */
import { useEffect, useRef, useState } from "react";
import { ApiError, errorMessage } from "../../api/client";
import { cliApi, type Login, type LoginRequest, type Receipt } from "./api";

class LoginLimits {
  static readonly pollMs = 1200;
}

interface Attempt {
  controller: AbortController;
  id?: string;
  committing?: boolean;
  resume?: () => void;
}

function discard(attempt: Attempt) {
  attempt.controller.abort();
  attempt.resume?.();
  if (attempt.id && !attempt.committing)
    void cliApi.cancel(attempt.id).catch(() => undefined);
}

export function useDeviceLogin(onSaved: (result: Receipt) => void) {
  const active = useRef<Attempt>();
  const [view, setView] = useState<Login>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [uncertain, setUncertain] = useState(false);

  useEffect(
    () => () => {
      if (active.current) discard(active.current);
      active.current = undefined;
    },
    [],
  );

  async function start(command: LoginRequest) {
    if (active.current || uncertain) return;
    const attempt: Attempt = { controller: new AbortController() };
    const { signal } = attempt.controller;
    active.current = attempt;
    setBusy(true);
    setError("");
    setView(undefined);
    try {
      // 创建请求不主动截断，否则卸载后无法取得待回收的 ID。
      let state = await cliApi.begin(command);
      attempt.id = state.login_id;
      if (signal.aborted) {
        discard(attempt);
        return;
      }
      while (!signal.aborted) {
        if (state.login_id !== attempt.id) throw new Error();
        setView(state);
        if (state.phase === "failed" || !state.remaining_seconds) {
          setError(
            state.phase === "failed"
              ? state.guidance
              : "登录已超时，请重新发起。",
          );
          discard(attempt);
          break;
        }
        if (state.phase === "ready") {
          attempt.committing = true;
          const result = await cliApi.finish(attempt.id, signal);
          if (!signal.aborted) onSaved(result);
          break;
        }
        await new Promise<void>((resolve) => {
          const timer = setTimeout(resolve, LoginLimits.pollMs);
          attempt.resume = () => {
            clearTimeout(timer);
            resolve();
          };
        });
        if (!signal.aborted) state = await cliApi.poll(attempt.id, signal);
      }
    } catch (cause) {
      if (signal.aborted) return;
      const unknown =
        attempt.committing &&
        (!(cause instanceof ApiError) || cause.status >= 500);
      if (unknown) setUncertain(true);
      setError(
        unknown
          ? "保存结果未知，请关闭并重新检测连接修订。"
          : errorMessage(cause),
      );
      discard(attempt);
    } finally {
      if (active.current === attempt) {
        active.current = undefined;
        setView(undefined);
        setBusy(false);
      }
    }
  }
  return { start, view, busy, error, uncertain };
}
