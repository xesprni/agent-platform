/** 一次登录只允许一次创建和一次保存。重试只用于剩余时限内的只读轮询。 */
import { useEffect, useRef, useState } from "react";
import {
  ApiError,
  errorMessage,
  ResponseContractError,
} from "../../api/client";
import { cliConstraints } from "../../api/generated/cliConstraints";
import {
  cliApi,
  type Login,
  type LoginRequest,
  type Preset,
  type Receipt,
} from "./api";

class LoginLimits {
  static readonly pollMs = 1200;
  static readonly backoffMs = [400, 800] as const;
  static readonly expired = "登录已超时，请重新发起。";
}

interface Attempt {
  controller: AbortController;
  created: Promise<Login>;
  committing?: boolean;
  cancellation?: Promise<unknown>;
  close?: () => void;
}

/** 卸载、用户取消与异常退出共用一次回收；创建响应迟到仍需等待其 ID。 */
function discard(attempt: Attempt) {
  attempt.controller.abort();
  if (!attempt.committing) {
    attempt.cancellation ??= attempt.created
      .then(({ login_id }) => cliApi.cancel(login_id))
      .catch(() => undefined);
  }
  return attempt.cancellation;
}

function waitForPoll(delay: number, signal: AbortSignal) {
  return new Promise<void>((resolve) => {
    const timer = setTimeout(done, delay);
    function done() {
      clearTimeout(timer);
      signal.removeEventListener("abort", done);
      resolve();
    }
    signal.addEventListener("abort", done, { once: true });
  });
}

function transient(cause: unknown) {
  return (
    (cause instanceof ApiError && cause.status >= 500 && cause.status < 600) ||
    (cause instanceof DOMException && cause.name === "TimeoutError") ||
    (cause instanceof TypeError &&
      /fetch|network|load failed|offline/i.test(cause.message))
  );
}

/** 只重试连续的瞬时故障；每次等待及 HTTP 请求都受同一个单调时钟截止时间约束。 */
async function nextView(id: string, deadline: number, signal: AbortSignal) {
  let delay: number = LoginLimits.pollMs;
  for (let retry = 0; ; retry++) {
    signal.throwIfAborted();
    const budget = deadline - performance.now();
    if (budget <= 0) throw new Error(LoginLimits.expired);
    await waitForPoll(Math.min(delay, budget), signal);
    signal.throwIfAborted();
    const remaining = deadline - performance.now();
    if (delay >= budget || remaining <= 0) throw new Error(LoginLimits.expired);
    try {
      return await cliApi.poll(
        id,
        AbortSignal.any([signal, AbortSignal.timeout(Math.ceil(remaining))]),
      );
    } catch (cause) {
      if (
        signal.aborted ||
        !transient(cause) ||
        retry >= LoginLimits.backoffMs.length
      )
        throw cause;
      delay = LoginLimits.backoffMs[retry];
    }
  }
}

export function useDeviceLogin(
  onSaved: (result: Receipt) => void,
  cli: Preset["cli"],
) {
  const expectedUrl = cliConstraints.verificationUrlsByCli[cli];
  const active = useRef<Attempt>();
  const onSavedRef = useRef(onSaved);
  const [view, setView] = useState<Login>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [uncertain, setUncertain] = useState(false);

  useEffect(() => {
    onSavedRef.current = onSaved;
  }, [onSaved]);
  useEffect(
    () => () => {
      if (active.current) void discard(active.current);
      active.current = undefined;
    },
    [],
  );

  function clearError() {
    if (!uncertain) setError("");
  }

  function close(onClose: () => void) {
    const attempt = active.current;
    if (!attempt) return onClose();
    if (attempt.committing) return;
    // finally 在回收完成后关闭弹窗，避免立即重新打开时仍占用旧名额。
    attempt.close = onClose;
    void discard(attempt);
  }

  async function start(command: LoginRequest) {
    if (active.current || uncertain) return;
    const attempt: Attempt = {
      controller: new AbortController(),
      created: cliApi.begin(command),
    };
    const { signal } = attempt.controller;
    active.current = attempt;
    setBusy(true);
    clearError();
    setView(undefined);
    try {
      let state = await attempt.created;
      const id = state.login_id;
      let deadline = Infinity;
      while (!signal.aborted && active.current === attempt) {
        if (
          state.login_id !== id ||
          (state.phase === "waiting" &&
            (!expectedUrl || state.verification_url !== expectedUrl))
        )
          throw new ResponseContractError();
        const now = performance.now();
        deadline = Math.min(deadline, now + state.remaining_seconds * 1000);
        if (state.phase === "failed") throw new Error(state.guidance);
        if (now >= deadline) throw new Error(LoginLimits.expired);
        setView(state);
        if (state.phase === "ready") {
          attempt.committing = true;
          const result = await cliApi.finish(id, signal);
          if (!signal.aborted && active.current === attempt)
            onSavedRef.current(result);
          break;
        }
        state = await nextView(id, deadline, signal);
      }
    } catch (cause) {
      if (signal.aborted || active.current !== attempt) return;
      const unknown =
        attempt.committing &&
        (!(cause instanceof ApiError) || cause.status >= 500);
      if (unknown) setUncertain(true);
      setError(
        unknown
          ? errorMessage(cause, "保存结果未知，请关闭并重新检测连接修订。")
          : errorMessage(cause),
      );
      setView(undefined);
      if (!unknown) {
        attempt.committing = false;
        await discard(attempt);
      }
    } finally {
      if (attempt.cancellation) await attempt.cancellation;
      if (active.current === attempt) {
        active.current = undefined;
        setView(undefined);
        setBusy(false);
        attempt.close?.();
      }
    }
  }
  return { start, close, clearError, view, busy, error, uncertain };
}
