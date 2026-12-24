/** 同一对象串行提交，只有服务端确认成功后才刷新。断流时保留已收到的阶段。 */
import { useEffect, useRef, useState } from "react";
import { ApiError, errorMessage } from "../../api/client";

export function useCliAction() {
  const active = useRef<AbortController>();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [uncertain, setUncertain] = useState(false);
  useEffect(() => () => active.current?.abort(), []);
  async function run(
    action: (signal: AbortSignal) => Promise<void>,
    mode: "read" | "write" | "confirm" = "read",
  ) {
    if (active.current || uncertain) return;
    const controller = new AbortController();
    active.current = controller;
    setError("");
    setPending(true);
    try {
      await action(controller.signal);
      return !controller.signal.aborted;
    } catch (cause) {
      if (controller.signal.aborted) return;
      const unknown =
        mode !== "read" &&
        (!(cause instanceof ApiError) || cause.status >= 500);
      const message = unknown
        ? errorMessage(
            cause,
            "提交结果未知。请关闭此窗口并重新检测，核对连接修订后再操作。",
          )
        : errorMessage(cause);
      if (unknown) setUncertain(true);
      setError(message);
      // 确认弹窗自带错误区，交由它展示同一条错误，不触发第二个提示。
      if (mode === "confirm") throw new Error(message);
    } finally {
      active.current = undefined;
      if (!controller.signal.aborted) setPending(false);
    }
  }
  function clearError() {
    if (!uncertain) setError("");
  }
  return { pending, error, uncertain, run, clearError };
}
