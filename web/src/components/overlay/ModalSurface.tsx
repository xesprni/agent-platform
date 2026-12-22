/** 浮层共享入口；栈统一持有键盘、背景隔离和滚动锁的生命周期。 */
import {
  createContext,
  useContext,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { useOverlayExit } from "./OverlayPresence";
import { modalStack } from "./modalStack";

interface ModalSurfaceProps {
  children: ReactNode;
  labelledBy: string;
  describedBy?: string;
  role?: "dialog" | "alertdialog";
  className?: string;
  dismissible: boolean;
  onClose: () => void;
  /** 保留挂载的阅读面关闭时不注册焦点/背景资源，嵌套层也同步隐藏。 */
  active?: boolean;
}

interface ParentSurfaceContext {
  host: HTMLElement | null;
  active: boolean;
}
const ParentSurface = createContext<ParentSurfaceContext | null>(null);

/** 非模态Portal只读跟随所属工作视图和模态祖先，不管理业务状态或请求。 */
export function useOverlayActivity(): boolean {
  return useContext(ParentSurface)?.active ?? true;
}

/** 保留的工作视图显式停用全部子Portal；只影响展示，不卸载业务或中断请求。 */
export function OverlayActivityScope({
  active,
  children,
}: {
  active: boolean;
  children: ReactNode;
}) {
  const parent = useContext(ParentSurface);
  const host = parent?.host ?? null;
  const visible = active && (parent?.active ?? true);
  const value = useMemo(() => ({ host, active: visible }), [host, visible]);
  return (
    <ParentSurface.Provider value={value}>{children}</ParentSurface.Provider>
  );
}

/** 仅最上层接管焦点和关闭；子层关闭后回到父层的原触发器。 */
export function ModalSurface({
  children,
  labelledBy,
  describedBy,
  role = "dialog",
  className = "",
  dismissible,
  onClose,
  active = true,
}: ModalSurfaceProps) {
  const [host] = useState(() => document.createElement("div"));
  const surface = useRef<HTMLDivElement>(null);
  const ancestor = useContext(ParentSurface);
  const parent = ancestor?.host ?? null;
  const exit = useOverlayExit();
  const allowed = ancestor?.active ?? true;
  const visible = active && allowed && !exit;
  const painted = allowed && (active || Boolean(exit));
  const context = useMemo(() => ({ host, active: visible }), [host, visible]);
  const callbacks = useRef({ dismissible, onClose });
  callbacks.current = { dismissible, onClose };

  useLayoutEffect(() => {
    host.className = "overlay-portal";
    document.body.appendChild(host);
    return () => host.remove();
  }, [host]);

  useLayoutEffect(() => {
    host.hidden = !painted;
  }, [host, painted]);

  const unregister = useRef<(() => void) | undefined>();
  useLayoutEffect(
    () => () => {
      unregister.current?.();
      unregister.current = undefined;
    },
    [host, parent],
  );

  useLayoutEffect(() => {
    const element = surface.current;
    if (!element || !visible) {
      // 在 DOM 提交后的布局阶段归还焦点，避免 React 将选区恢复到仍在绘制的退场控件。
      unregister.current?.();
      unregister.current = undefined;
      return;
    }
    unregister.current = modalStack.register({
      host,
      surface: element,
      parent,
      close: () => {
        if (callbacks.current.dismissible) callbacks.current.onClose();
      },
    });
  }, [host, parent, visible]);

  return createPortal(
    <ParentSurface.Provider value={context}>
      <div
        data-overlay-exit={painted ? (exit ?? undefined) : undefined}
        aria-hidden={!visible || undefined}
        ref={(element) => {
          element?.toggleAttribute("inert", !visible);
        }}
        className={`overlay-backdrop ${className}`}
        onClick={(event) => {
          if (event.target === event.currentTarget)
            modalStack.requestClose(host);
        }}
      >
        <div
          ref={surface}
          className="overlay-surface"
          role={role}
          aria-modal="true"
          aria-labelledby={labelledBy}
          aria-describedby={describedBy}
          tabIndex={-1}
        >
          {children}
        </div>
      </div>
    </ParentSurface.Provider>,
    host,
  );
}
