/** 弹窗与抽屉共用本地关闭保护，不注册路由 blocker，也不代替业务提交。 */
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { useOverlayExit } from "./OverlayPresence";
import { ConfirmationDialog } from "./ConfirmationDialog";

interface ProtectedCloseOptions {
  dirty: boolean;
  pending: boolean;
  contextKey?: string;
  onClose: () => void;
}

/** 容器按 contextKey 重挂载会话；旧确认和回调不能关闭新对象。 */
export function useProtectedClose({
  dirty,
  pending,
  contextKey,
  onClose,
}: ProtectedCloseOptions) {
  const exiting = Boolean(useOverlayExit());
  const [openedContext] = useState(contextKey);
  const [confirming, setConfirming] = useState(false);
  const active = useRef(true);
  const latest = useRef({ dirty, pending, contextKey, onClose });
  latest.current = { dirty, pending, contextKey, onClose };
  const isCurrent = openedContext === contextKey;

  useLayoutEffect(() => {
    active.current = !exiting;
    return () => {
      active.current = false;
    };
  }, [exiting]);
  useEffect(() => {
    if (!dirty || pending || !isCurrent) setConfirming(false);
  }, [dirty, pending, isCurrent]);

  const requestClose = useCallback(() => {
    const current = latest.current;
    if (
      !active.current ||
      current.pending ||
      current.contextKey !== openedContext
    )
      return;
    if (current.dirty) setConfirming(true);
    else current.onClose();
  }, [openedContext]);

  const confirmation = (
    <ConfirmationDialog
      open={confirming && dirty && !pending && isCurrent}
      contextKey={contextKey ?? "local-overlay"}
      title="放弃未保存的修改？"
      description="关闭后将放弃此处尚未保存的输入。继续编辑可保留当前内容。"
      cancelLabel="继续编辑"
      confirmLabel="放弃修改并关闭"
      tone="danger"
      onClose={() => setConfirming(false)}
      onConfirm={async () => {
        const current = latest.current;
        if (
          !active.current ||
          current.pending ||
          current.contextKey !== openedContext
        )
          throw new Error("操作上下文已变化，请重新检查当前任务。");
        current.onClose();
      }}
    />
  );
  return { requestClose, confirmation, isCurrent };
}
