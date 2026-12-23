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
    write = false,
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
      if (write && (!(cause instanceof ApiError) || cause.status >= 500)) {
        setUncertain(true);
        setError(
          "提交结果未知。请关闭此窗口并刷新目录，核对连接修订后再操作。",
        );
      } else {
        setError(errorMessage(cause));
      }
    } finally {
      active.current = undefined;
      if (!controller.signal.aborted) setPending(false);
    }
  }
  return { pending, error, uncertain, run };
}
