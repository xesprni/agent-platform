/** 写入结果未知与成功重读失败分开记录；核验只执行GET，不重发副作用。 */
import { useRef, useState } from "react";
import { ApiError, errorMessage } from "../../api/client";
import { useOperationScope } from "./useOperationScope";
export function useManagedAction() {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [phase, setPhase] = useState<"ready" | "submitted" | "unknown">(
    "ready",
  );
  const busy = useRef(false);
  const submitted = useRef(false);
  const scope = useOperationScope();
  const execute = async (
    write: () => Promise<void>,
    verify?: () => Promise<void>,
  ) => {
    const context = scope.capture();
    if (busy.current || phase === "unknown" || !scope.isMounted(context))
      return;
    busy.current = true;
    setPending(true);
    setError("");
    try {
      if (!submitted.current) {
        scope.assertCurrent(context);
        try {
          await write();
          submitted.current = true;
          if (scope.isMounted(context)) setPhase("submitted");
        } catch (cause) {
          if (
            !(
              cause instanceof ApiError &&
              cause.status >= 400 &&
              cause.status < 500
            )
          ) {
            submitted.current = true;
            if (scope.isMounted(context)) setPhase("unknown");
          }
          throw cause;
        }
      }
      scope.assertCurrent(context);
      await verify?.();
    } catch (cause) {
      if (scope.isMounted(context))
        setError(
          `${submitted.current ? "写入已发送，请核验权威状态，不能再次提交。" : ""}${errorMessage(cause)}`,
        );
    } finally {
      busy.current = false;
      if (scope.isMounted(context)) setPending(false);
    }
  };
  const verify = async (read: () => Promise<void>) => {
    const context = scope.capture();
    if (busy.current || !scope.isMounted(context)) return;
    busy.current = true;
    setPending(true);
    try {
      scope.assertCurrent(context);
      await read();
      if (scope.isMounted(context)) setError("");
    } catch (cause) {
      if (scope.isMounted(context)) setError(errorMessage(cause));
    } finally {
      busy.current = false;
      if (scope.isMounted(context)) setPending(false);
    }
  };
  return { pending, error, phase, execute, verify };
}
