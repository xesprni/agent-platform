/** 在控制显示的位置保留退场画面；业务关闭和模态栈释放仍于当次提交生效。 */
import {
  createContext,
  useContext,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { afterExitTransition } from "./afterExitTransition";

const ExitContext = createContext<string | null>(null);

/** 退出标识供视觉层停用输入，并将实际 CSS 过渡关联到所属显示边界。 */
export function useOverlayExit(): string | null {
  return useContext(ExitContext);
}

interface OverlayPresenceProps {
  children: ReactNode;
  open?: boolean;
  keepMounted?: boolean;
}

/** 支持受控 open 和按条件挂载的任务。重新打开普通任务时创建新会话，常驻抽屉沿用草稿。 */
export function OverlayPresence({
  children,
  open: controlledOpen,
  keepMounted = false,
}: OverlayPresenceProps) {
  const open = controlledOpen ?? Boolean(children);
  const id = useId();
  const parentExit = useOverlayExit();
  const lastContent = useRef<ReactNode>(null);
  const [session, setSession] = useState({ open, exiting: false, key: 0 });
  if (session.open !== open) {
    setSession({
      open,
      exiting: !open,
      key: open && !keepMounted ? session.key + 1 : session.key,
    });
  }

  useLayoutEffect(() => {
    if (open && controlledOpen === undefined) lastContent.current = children;
    else if (!session.exiting) lastContent.current = null;
  }, [children, controlledOpen, open, session.exiting]);

  useLayoutEffect(() => {
    if (!session.exiting) return;
    // 子层已提交关闭样式；只等本层遮罩的透明度，不等待正文中可能无限循环的动画。
    const backdrop = document.querySelector<HTMLElement>(
      `[data-overlay-exit="${id}"]`,
    );
    return afterExitTransition(backdrop, () =>
      setSession((previous) => ({ ...previous, exiting: false })),
    );
  }, [id, session.exiting]);

  if (!open && !session.exiting && !keepMounted) return null;
  return (
    <ExitContext.Provider
      key={session.key}
      value={parentExit ?? (session.exiting ? id : null)}
    >
      {children || (session.exiting ? lastContent.current : null)}
    </ExitContext.Provider>
  );
}
