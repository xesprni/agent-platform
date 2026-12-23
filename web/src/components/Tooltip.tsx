/** 自绘提示复用最近模态层，不加载外部内容，也不接管焦点。 */
import {
  cloneElement,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type HTMLAttributes,
  type ReactElement,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { useOverlayActivity } from "./overlay/ModalSurface";

export interface TooltipProps {
  content: ReactNode;
  children: ReactElement<HTMLAttributes<HTMLElement>>;
  disabled?: boolean;
  /** 仅在用户触发提示时检查截断等布局条件。 */
  canReveal?: () => boolean;
  /** 帮助图标可通过点击切换，触屏不依赖悬停。 */
  clickToToggle?: boolean;
}

class TooltipDefaults {
  static readonly revealDelayMs = 300;
}

/** 悬停或键盘聚焦显示；Escape 仅隐藏提示，不关闭所属任务。 */
export function Tooltip({
  content,
  children,
  disabled = false,
  canReveal,
  clickToToggle = false,
}: TooltipProps) {
  const surfaceActive = useOverlayActivity();
  const enabled = surfaceActive && !disabled;
  const enabledRef = useRef(enabled);
  enabledRef.current = enabled;
  const id = useId();
  const anchor = useRef<HTMLSpanElement>(null);
  const bubble = useRef<HTMLDivElement>(null);
  const revealTimer = useRef<number>();
  const [open, setOpen] = useState(false);
  const visible = open && enabled;
  const [position, setPosition] = useState({ top: 0, left: 0 });
  function hide() {
    window.clearTimeout(revealTimer.current);
    setOpen(false);
  }
  function reveal() {
    if (!enabledRef.current || (canReveal && !canReveal())) return hide();
    window.clearTimeout(revealTimer.current);
    // 短暂停留才显示，避免任务初始回焦或快速跨越图标时闪现提示。
    revealTimer.current = window.setTimeout(() => {
      if (enabledRef.current) setOpen(true);
    }, TooltipDefaults.revealDelayMs);
  }
  useLayoutEffect(() => () => window.clearTimeout(revealTimer.current), []);
  useLayoutEffect(() => {
    if (!visible) return;
    function positionTooltip() {
      if (!anchor.current || !bubble.current) return;
      const bounds = anchor.current.getBoundingClientRect();
      const tooltip = bubble.current.getBoundingClientRect();
      const gap = 8;
      setPosition({
        top: Math.max(
          gap,
          Math.min(
            bounds.top >= tooltip.height + gap
              ? bounds.top - tooltip.height - gap
              : bounds.bottom + gap,
            window.innerHeight - tooltip.height - gap,
          ),
        ),
        left: Math.max(
          gap,
          Math.min(
            bounds.left + (bounds.width - tooltip.width) / 2,
            window.innerWidth - tooltip.width - gap,
          ),
        ),
      });
    }
    function dismiss(event: KeyboardEvent) {
      if (event.key !== "Escape") return;
      // 悬停的说明不能抢占另一个输入/菜单的 Escape；仅焦点所属提示消费事件。
      if (
        event.target instanceof Node &&
        anchor.current?.contains(event.target)
      ) {
        event.preventDefault();
        event.stopImmediatePropagation();
      }
      setOpen(false);
    }
    function outside(event: PointerEvent) {
      if (
        clickToToggle &&
        event.target instanceof Node &&
        !anchor.current?.contains(event.target)
      )
        hide();
    }
    positionTooltip();
    document.addEventListener("keydown", dismiss, true);
    document.addEventListener("pointerdown", outside);
    window.addEventListener("resize", positionTooltip);
    window.addEventListener("scroll", positionTooltip, true);
    return () => {
      document.removeEventListener("keydown", dismiss, true);
      document.removeEventListener("pointerdown", outside);
      window.removeEventListener("resize", positionTooltip);
      window.removeEventListener("scroll", positionTooltip, true);
    };
  }, [visible, clickToToggle]);
  useLayoutEffect(() => {
    if (!enabled) hide();
  }, [enabled]);
  const host =
    anchor.current?.closest('[role="dialog"], [role="alertdialog"]') ??
    document.body;
  return (
    <>
      <span
        ref={anchor}
        className="ui-tooltip-anchor"
        data-tooltip-open={visible ? "true" : undefined}
        onMouseEnter={reveal}
        onMouseLeave={hide}
        onFocus={reveal}
        onBlur={hide}
        onClick={
          clickToToggle
            ? () => {
                if (!enabledRef.current || (canReveal && !canReveal()))
                  return hide();
                window.clearTimeout(revealTimer.current);
                setOpen((value) => !value);
              }
            : undefined
        }
      >
        {cloneElement(children, {
          "aria-describedby":
            [children.props["aria-describedby"], visible ? id : ""]
              .filter(Boolean)
              .join(" ") || undefined,
        })}
      </span>
      {visible &&
        createPortal(
          <div
            ref={bubble}
            id={id}
            role="tooltip"
            className="ui-tooltip"
            style={position}
          >
            {content}
          </div>,
          host,
        )}
    </>
  );
}
