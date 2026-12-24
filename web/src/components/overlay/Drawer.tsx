import { Reference } from "../DebugMode";
/** 模态侧栏供导航和对象辅助任务使用，关闭保护只处理本地输入。 */
import { useId, type ReactNode } from "react";
import { X } from "lucide-react";
import { Button, IconButton } from "../Button";
import { OverlayPresence } from "./OverlayPresence";
import { ModalSurface } from "./ModalSurface";
import { useProtectedClose } from "./useProtectedClose";
export interface DrawerProps {
  open: boolean;
  title: string;
  onClose: () => void;
  children: ReactNode;
  placement?: "left" | "right";
  size?: "small" | "medium" | "large";
  description?: ReactNode;
  /** 业务提交动作；容器在其前面提供受保护的取消按钮。 */
  footer?: ReactNode;
  dirty?: boolean;
  pending?: boolean;
  /** 含身份、对象及修订；变化时重挂载为新会话，旧确认作废。 */
  contextKey?: string;
  /** 关闭时隐藏同一实例；本地草稿仍由调用方保存或在onClose中明确重置。 */
  keepMounted?: boolean;
}
export function Drawer(props: DrawerProps) {
  return (
    <OverlayPresence open={props.open} keepMounted={props.keepMounted}>
      <DrawerSession key={props.contextKey} {...props} />
    </OverlayPresence>
  );
}
function DrawerSession({
  open,
  title,
  onClose,
  children,
  placement = "right",
  size = "small",
  description,
  footer,
  dirty = false,
  pending = false,
  contextKey,
}: DrawerProps) {
  const id = useId();
  const { requestClose, confirmation, isCurrent } = useProtectedClose({
    dirty: open && dirty,
    pending: open && pending,
    contextKey,
    onClose,
  });
  return isCurrent ? (
    <ModalSurface
      active={open}
      labelledBy={id}
      describedBy={description ? `${id}-description` : undefined}
      className={`drawer-overlay drawer-overlay--${placement} drawer-overlay--${size}`}
      dismissible={!pending}
      onClose={requestClose}
    >
      <header className="drawer-heading">
        <div>
          <h2 id={id}>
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
          label="关闭侧栏"
          variant="quiet"
          onClick={requestClose}
          disabled={pending}
        >
          <X size={20} aria-hidden="true" />
        </IconButton>
      </header>
      <div className="drawer-content" aria-busy={pending || undefined}>
        {children}
      </div>
      {footer && (
        <footer className="drawer-footer">
          <Button onClick={requestClose} disabled={pending}>
            取消
          </Button>
          {footer}
        </footer>
      )}
      {confirmation}
    </ModalSurface>
  ) : null;
}
