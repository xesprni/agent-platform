import { Reference } from "../DebugMode";
/** 短表单的受保护容器；业务字段、校验、请求和成功后的刷新由调用方负责。 */
import { useId, type ReactNode } from "react";
import { X } from "lucide-react";
import { Button, IconButton } from "../Button";
import { OverlayPresence } from "./OverlayPresence";
import { ModalSurface } from "./ModalSurface";
import { useProtectedClose } from "./useProtectedClose";

export interface FormDialogProps {
  open: boolean;
  title: string;
  onClose: () => void;
  children: ReactNode;
  description?: ReactNode;
  /** 业务提交动作；容器在其前面提供受保护的取消按钮。 */
  footer?: ReactNode;
  /** 操作已有持久回执时可用“关闭”，避免暗示取消已受理动作。 */
  cancelLabel?: string;
  dirty?: boolean;
  pending?: boolean;
  /** 含身份、对象及修订；变化时重挂载为新会话，旧确认作废。 */
  contextKey?: string;
}

/** pending 期间阻止用户关闭。受控关闭立即停用交互，移除权限边界时直接卸载。 */
export function FormDialog(props: FormDialogProps) {
  return (
    <OverlayPresence open={props.open}>
      <FormDialogSession key={props.contextKey} {...props} />
    </OverlayPresence>
  );
}

function FormDialogSession({
  title,
  onClose,
  children,
  description,
  footer,
  cancelLabel = "取消",
  dirty = false,
  pending = false,
  contextKey,
}: FormDialogProps) {
  const id = useId();
  const { requestClose, confirmation, isCurrent } = useProtectedClose({
    dirty,
    pending,
    contextKey,
    onClose,
  });
  if (!isCurrent) return null;
  return (
    <ModalSurface
      labelledBy={`${id}-title`}
      describedBy={description ? `${id}-description` : undefined}
      className="form-dialog-overlay"
      dismissible={!pending}
      onClose={requestClose}
    >
      <header className="form-dialog-heading">
        <div>
          <h2 id={`${id}-title`}>
            <Reference value={title} />
          </h2>
          {description && (
            <div id={`${id}-description`} className="dialog-description">
              {typeof description === "string" ? (
                <Reference value={description} />
              ) : (
                description
              )}
            </div>
          )}
        </div>
        <IconButton
          label="关闭弹窗"
          variant="quiet"
          onClick={requestClose}
          disabled={pending}
        >
          <X size={20} aria-hidden="true" />
        </IconButton>
      </header>
      <div className="form-dialog-content" aria-busy={pending || undefined}>
        {children}
      </div>
      {footer && (
        <footer className="dialog-actions">
          <Button onClick={requestClose} disabled={pending}>
            {cancelLabel}
          </Button>
          {footer}
        </footer>
      )}
      {confirmation}
    </ModalSurface>
  );
}
