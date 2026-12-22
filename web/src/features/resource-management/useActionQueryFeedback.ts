/** 动作重读失败交由确认会话反馈；抑制只属于该请求上下文，不能吞掉后续分页错误。 */
import { useCallback, useRef, useState } from "react";

interface ActionQueryFeedbackOptions {
  error: string;
  reload: () => void;
  reloadAsync: () => Promise<void>;
}
export function useActionQueryFeedback({
  error,
  reload,
  reloadAsync,
}: ActionQueryFeedbackOptions) {
  const [failedAction, setFailedAction] = useState<{
    request: () => Promise<void>;
  } | null>(null);
  const currentRequest = useRef(reloadAsync);
  currentRequest.current = reloadAsync;
  // useRequest以load依赖固定reloadAsync身份；旧动作迟到不能覆盖新请求的失败归属。
  const reloadForAction = useCallback(async () => {
    try {
      await reloadAsync();
    } catch (cause) {
      if (currentRequest.current === reloadAsync)
        setFailedAction({ request: reloadAsync });
      throw cause;
    }
  }, [reloadAsync]);
  const refresh = useCallback(() => {
    setFailedAction(null);
    reload();
  }, [reload]);
  return {
    readError: failedAction?.request === reloadAsync ? "" : error,
    reloadForAction,
    refresh,
  };
}
