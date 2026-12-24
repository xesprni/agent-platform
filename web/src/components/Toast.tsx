import { DiagnosticText } from "./DebugMode";
/** 浮动反馈共用主题和模态宿主；错误保留到显式关闭，不占业务布局。 */
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { AlertCircle, CircleCheck, Info, X } from "lucide-react";
import { Button, IconButton } from "./Button";
import { modalStack } from "./overlay/modalStack";
import "./toast.css";

class ToastDefaults {
  static readonly durationMs = 3000;
  static readonly maxVisible = 3;
}
export interface ToastOptions {
  message: string;
  /** 同一动作替换旧提示，避免连续复制撑满屏幕。 */
  key?: string;
  variant?: "success" | "error" | "info";
  /** null保持到关闭；默认成功/信息3秒，错误不自动消失。 */
  durationMs?: number | null;
  action?: {
    label: string;
    onClick: () => void | Promise<void>;
    disabled?: boolean;
  };
}
interface ToastItem extends ToastOptions {
  id: number;
  lifetime: ToastLifetime | null;
}
/** 倒计时独立于Portal内容生命周期，切换模态宿主不能重新赠送三秒。 */
class ToastLifetime {
  private startedAt = 0;
  private running = false;
  constructor(private remainingMs: number) {}

  /** 返回剩余毫秒数；计时器由挂载的Toast持有，重复启动先结算已用时间。 */
  start(): number {
    this.pause();
    this.startedAt = Date.now();
    this.running = true;
    return this.remainingMs;
  }

  /** 多次暂停不会重复扣时，Portal卸载与用户悬停可安全共用。 */
  pause(): void {
    if (!this.running) return;
    this.remainingMs = Math.max(
      0,
      this.remainingMs - (Date.now() - this.startedAt),
    );
    this.running = false;
  }
}
interface ToastContextValue {
  notify: (options: string | ToastOptions) => void;
  dismiss: (key: string) => void;
  available: boolean;
}
// 共享阅读组件可独立挂载；应用根始终提供真实Provider，独立宿主可按需接入。
const ToastContext = createContext<ToastContextValue>({
  notify: () => undefined,
  dismiss: () => undefined,
  available: false,
});
export function useToast(): ToastContextValue {
  return useContext(ToastContext);
}

/** Provider跨路由持续存在；身份更换由应用使用key重建，避免跨身份保留提示。 */
export function ToastProvider({ children }: { children: ReactNode }) {
  const activeSurface = useSyncExternalStore(
    modalStack.subscribe,
    modalStack.getActiveSurface,
  );
  const [items, setItems] = useState<ToastItem[]>([]);
  const sequence = useRef(0);
  const notify = useCallback((options: string | ToastOptions) => {
    const value = typeof options === "string" ? { message: options } : options;
    const key = value.key ?? value.message;
    const duration =
      value.durationMs === undefined
        ? value.variant === "error"
          ? null
          : ToastDefaults.durationMs
        : value.durationMs;
    const item = {
      ...value,
      key,
      id: ++sequence.current,
      lifetime:
        duration !== null && duration > 0 ? new ToastLifetime(duration) : null,
    };
    setItems((current) =>
      [...current.filter((entry) => entry.key !== key), item].slice(
        -ToastDefaults.maxVisible,
      ),
    );
  }, []);
  const dismiss = useCallback(
    (id: number) =>
      setItems((current) => current.filter((item) => item.id !== id)),
    [],
  );
  const dismissKey = useCallback((key: string) => {
    setItems((current) => current.filter((item) => item.key !== key));
  }, []);
  const context = useMemo(
    () => ({ notify, dismiss: dismissKey, available: true }),
    [notify, dismissKey],
  );
  return (
    <ToastContext.Provider value={context}>
      {children}
      {createPortal(
        <div
          className="toast-viewport"
          aria-label="操作反馈"
          aria-live="polite"
          aria-relevant="additions text"
        >
          {items.map((item) => (
            <ToastNotice key={item.id} item={item} onDismiss={dismiss} />
          ))}
        </div>,
        activeSurface ?? document.body,
      )}
    </ToastContext.Provider>
  );
}

/** 悬停/聚焦时暂停剩余时间，恢复后继续倒计时；卸载不遗留定时器。 */
function ToastNotice({
  item,
  onDismiss,
}: {
  item: ToastItem;
  onDismiss: (id: number) => void;
}) {
  const timer = useRef<number>();
  const pauses = useRef(new Set<"pointer" | "focus">());
  const actionBusy = useRef(false);
  const mounted = useRef(false);
  const [actionPending, setActionPending] = useState(false);
  const start = useCallback(() => {
    window.clearTimeout(timer.current);
    if (!item.lifetime) return;
    timer.current = window.setTimeout(
      () => onDismiss(item.id),
      item.lifetime.start(),
    );
  }, [item.id, item.lifetime, onDismiss]);
  useEffect(() => {
    mounted.current = true;
    start();
    return () => {
      mounted.current = false;
      window.clearTimeout(timer.current);
      item.lifetime?.pause();
    };
  }, [start, item.lifetime]);
  function pause(reason: "pointer" | "focus") {
    if (!pauses.current.size) {
      item.lifetime?.pause();
      window.clearTimeout(timer.current);
    }
    pauses.current.add(reason);
  }
  function resume(reason: "pointer" | "focus") {
    pauses.current.delete(reason);
    if (!pauses.current.size) start();
  }
  return (
    <div
      className={`toast-notice toast-notice--${item.variant ?? "success"}`}
      role={item.variant === "error" ? "alert" : "status"}
      aria-atomic="true"
      onMouseEnter={() => pause("pointer")}
      onMouseLeave={() => resume("pointer")}
      onFocus={() => pause("focus")}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) resume("focus");
      }}
    >
      {item.variant === "error" ? (
        <AlertCircle size={18} aria-hidden="true" />
      ) : item.variant === "info" ? (
        <Info size={18} aria-hidden="true" />
      ) : (
        <CircleCheck size={18} aria-hidden="true" />
      )}
      <div className="toast-notice__content">
        <span>
          <DiagnosticText value={item.message} />
        </span>
        {item.action && (
          <Button
            variant="quiet"
            disabled={item.action.disabled || actionPending}
            loading={actionPending}
            onClick={async () => {
              if (!item.action || actionBusy.current || item.action.disabled)
                return;
              actionBusy.current = true;
              setActionPending(true);
              try {
                // 重试由业务所有者保持错误/unknown状态，Toast不清除写入防重锁。
                await item.action.onClick();
              } catch {
                // 请求失败由同一Feedback源更新，当前提示继续可见。
              } finally {
                actionBusy.current = false;
                if (mounted.current) setActionPending(false);
              }
            }}
          >
            {item.action.label}
          </Button>
        )}
      </div>
      <IconButton
        variant="quiet"
        label="关闭提示"
        onClick={() => onDismiss(item.id)}
      >
        <X size={13} aria-hidden="true" />
      </IconButton>
    </div>
  );
}
