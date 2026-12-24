import { Reference } from "../DebugMode";
/** 站内异步确认：绑定展示时的对象版本，失败保留，提交期间防重且不可关闭。 */
import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { AlertTriangle } from "lucide-react";
import { Button } from "../Button";
import { Feedback } from "../feedback";
import { OverlayPresence, useOverlayExit } from "./OverlayPresence";
import { ModalSurface } from "./ModalSurface";
export interface ConfirmationDialogProps {
  open: boolean;
  /** 必须包含对象标识及当前修订/CAS版本；变化即作废旧确认。 */
  contextKey: string;
  title: string;
  description?: ReactNode;
  confirmLabel: string;
  /** 本地字段尚未通过校验时阻止确认；不能替代onConfirm内的最终业务校验。 */
  confirmDisabled?: boolean;
  cancelLabel?: string;
  tone?: "primary" | "danger";
  children?: ReactNode;
  /** 必须 await 实际请求；失败抛出异常，不能传入吞异常的 mutation.run。 */
  onConfirm: () => Promise<void>;
  onClose: () => void;
}
export function ConfirmationDialog(props: ConfirmationDialogProps) {
  return (
    <OverlayPresence open={props.open}>
      <ConfirmationSession {...props} />
    </OverlayPresence>
  );
}
function ConfirmationSession({
  contextKey,
  title,
  description,
  confirmLabel,
  confirmDisabled = false,
  cancelLabel = "取消",
  tone = "primary",
  children,
  onConfirm,
  onClose,
}: ConfirmationDialogProps) {
  const exiting = Boolean(useOverlayExit());
  const [openedContext] = useState(contextKey);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const submitting = useRef(false);
  const active = useRef(true);
  const currentContext = useRef(contextKey);
  currentContext.current = contextKey;
  const close = useRef(onClose);
  close.current = onClose;
  const id = useId();
  useLayoutEffect(() => {
    active.current = !exiting;
    return () => {
      active.current = false;
    };
  }, [exiting]);
  useEffect(() => {
    if (!exiting && contextKey !== openedContext) close.current();
  }, [contextKey, openedContext, exiting]);
  async function confirm() {
    if (
      !active.current ||
      confirmDisabled ||
      submitting.current ||
      currentContext.current !== openedContext
    )
      return;
    submitting.current = true;
    setPending(true);
    setError("");
    try {
      await onConfirm();
      if (active.current && currentContext.current === openedContext)
        close.current();
    } catch (cause) {
      if (active.current && currentContext.current === openedContext)
        setError(
          cause instanceof Error
            ? cause.message
            : "操作未完成，请检查当前状态后重试。",
        );
    } finally {
      if (active.current) {
        submitting.current = false;
        setPending(false);
      }
    }
  }
  if (contextKey !== openedContext) return null;
  return (
    <ModalSurface
      labelledBy={`${id}-title`}
      describedBy={description ? `${id}-description` : undefined}
      role="alertdialog"
      className="confirmation-overlay"
      dismissible={!pending}
      onClose={onClose}
    >
      <header className="dialog-heading">
        {tone === "danger" && (
          <AlertTriangle className="danger-icon" size={22} aria-hidden="true" />
        )}
        <h2 id={`${id}-title`}>
          <Reference value={title} />
        </h2>
      </header>
      {description && (
        <div id={`${id}-description`} className="dialog-description">
          {typeof description === "string" ? (
            <Reference value={description} />
          ) : (
            description
          )}
        </div>
      )}
      {children && <div className="dialog-context">{children}</div>}
      <Feedback error={error} />
      {pending && (
        <p className="dialog-pending" role="status">
          正在处理，请等待服务端确认。关闭页面不会撤回已提交的请求。
        </p>
      )}
      <footer className="dialog-actions">
        <Button data-dialog-initial disabled={pending} onClick={onClose}>
          {cancelLabel}
        </Button>
        <Button
          variant={tone}
          disabled={confirmDisabled}
          loading={pending}
          onClick={() => void confirm()}
        >
          {confirmLabel}
        </Button>
      </footer>
    </ModalSurface>
  );
}
