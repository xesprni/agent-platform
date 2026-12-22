/** 低频动作菜单；调用方决定权限和业务确认，异步失败留在菜单中供用户处理。 */
import {
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { ChevronDown, Ellipsis } from "lucide-react";
import { Button } from "./Button";
import { Tooltip } from "./Tooltip";
import { Feedback } from "./feedback";
import { usePopupPresence } from "./overlay/usePopupPresence";
import { positionPopup } from "./popupPosition";
import { useOverlayActivity } from "./overlay/ModalSurface";
import "./action-menu.css";

export interface ActionMenuItem {
  id: string;
  label: string;
  onSelect: () => void | Promise<void>;
  disabled?: boolean;
  danger?: boolean;
  icon?: ReactNode;
  group?: string;
  description?: string;
}

export interface ActionMenuProps {
  label?: string;
  /** 移动端在菜单内显示完整对象名称，避免横滚后失去操作上下文。 */
  contextLabel?: string;
  items: readonly ActionMenuItem[];
  triggerVariant?: "icon" | "label";
  /** 图标模式的语义图标，默认保留更多操作省略号。 */
  triggerIcon?: ReactNode;
  /** 目录行直接展示同一组动作；详情和设置默认继续使用菜单。 */
  presentation?: "menu" | "inline";
}

class ActionMenuLayout {
  static readonly width = 176;
}

/** 支持方向键、Home/End、Escape 与 Tab；关闭仅在菜单仍拥有焦点时恢复触发器。 */
export function ActionMenu({
  label = "更多操作",
  contextLabel,
  items,
  triggerVariant = "icon",
  triggerIcon,
  presentation = "menu",
}: ActionMenuProps) {
  const surfaceActive = useOverlayActivity();
  const surfaceActivity = useRef(surfaceActive);
  surfaceActivity.current = surfaceActive;
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const itemButtons = useRef(new Map<string, HTMLButtonElement>());
  const initialFocus = useRef<"first" | "last">("first");
  const selectedItem = useRef<string | null>(null);
  const generation = useRef(0);
  const busy = useRef(false);
  const mounted = useRef(false);
  const [open, setOpen] = useState(false);
  const visible = open && surfaceActive;
  const painted = usePopupPresence(visible, menu);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [position, setPosition] = useState({
    top: 0,
    left: 0,
    width: ActionMenuLayout.width,
    maxHeight: 0,
  });

  useLayoutEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  function ownsFocus(): boolean {
    return (
      document.activeElement === trigger.current ||
      Boolean(menu.current?.contains(document.activeElement))
    );
  }

  function closeMenu(restoreFocus = true) {
    generation.current += 1;
    if (restoreFocus && surfaceActivity.current && ownsFocus())
      trigger.current?.focus();
    setOpen(false);
  }

  function openMenu(focus: "first" | "last" = "first") {
    if (!surfaceActivity.current) return;
    initialFocus.current = focus;
    generation.current += 1;
    setError("");
    setOpen(true);
  }

  useLayoutEffect(() => {
    if (!surfaceActive) {
      generation.current += 1;
      setOpen(false);
      setError("");
    }
  }, [surfaceActive]);

  useLayoutEffect(() => {
    if (!visible) return;
    function reposition() {
      if (!trigger.current || !menu.current) return;
      setPosition(
        positionPopup({
          trigger: trigger.current,
          popup: menu.current,
          width: ActionMenuLayout.width,
          align: "end",
        }),
      );
    }
    reposition();
    const enabled = Array.from(itemButtons.current.values()).filter(
      (button) => !button.disabled,
    );
    const target =
      initialFocus.current === "last" ? enabled.at(-1) : enabled[0];
    (target ?? menu.current)?.focus();
    function outside(event: Event) {
      if (
        event.target instanceof Node &&
        !menu.current?.contains(event.target) &&
        !trigger.current?.contains(event.target)
      ) {
        generation.current += 1;
        setOpen(false);
      }
    }
    document.addEventListener("pointerdown", outside);
    document.addEventListener("focusin", outside);
    window.addEventListener("resize", reposition);
    window.addEventListener("scroll", reposition, true);
    const observer =
      typeof ResizeObserver !== "undefined"
        ? new ResizeObserver(reposition)
        : null;
    if (menu.current) observer?.observe(menu.current);
    if (trigger.current) observer?.observe(trigger.current);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("focusin", outside);
      window.removeEventListener("resize", reposition);
      window.removeEventListener("scroll", reposition, true);
      observer?.disconnect();
    };
  }, [visible]);

  useLayoutEffect(() => {
    if (
      visible &&
      !pending &&
      error &&
      (document.activeElement === trigger.current ||
        menu.current?.contains(document.activeElement)) &&
      selectedItem.current
    ) {
      itemButtons.current.get(selectedItem.current)?.focus();
    }
  }, [visible, pending, error]);

  function handleKey(event: KeyboardEvent<HTMLDivElement>) {
    if (!surfaceActivity.current) return;
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      closeMenu();
      return;
    }
    if (event.key === "Tab") {
      closeMenu();
      return;
    }
    const enabled = Array.from(itemButtons.current.values()).filter(
      (button) => !button.disabled,
    );
    const current = enabled.findIndex(
      (button) => button === document.activeElement,
    );
    let next: number;
    if (event.key === "Home") next = 0;
    else if (event.key === "End") next = enabled.length - 1;
    else if (event.key === "ArrowDown") next = (current + 1) % enabled.length;
    else if (event.key === "ArrowUp")
      next = (current - 1 + enabled.length) % enabled.length;
    else return;
    event.preventDefault();
    enabled[next]?.focus();
  }

  async function select(item: ActionMenuItem) {
    if (
      !surfaceActivity.current ||
      item.disabled ||
      busy.current ||
      (presentation === "menu" && !visible)
    )
      return;
    const selectedGeneration = generation.current;
    busy.current = true;
    selectedItem.current = item.id;
    // 业务回调可能立即打开确认层；先稳定来源焦点，避免子层记住即将卸载的菜单。
    (presentation === "inline"
      ? itemButtons.current.get(item.id)
      : trigger.current
    )?.focus();
    setPending(true);
    setError("");
    try {
      await item.onSelect();
      if (
        mounted.current &&
        surfaceActivity.current &&
        selectedGeneration === generation.current
      )
        closeMenu();
    } catch (failure) {
      if (
        mounted.current &&
        surfaceActivity.current &&
        selectedGeneration === generation.current
      ) {
        setError(
          failure instanceof Error && failure.message
            ? failure.message
            : "操作失败，请重试。",
        );
      }
    } finally {
      busy.current = false;
      if (mounted.current) setPending(false);
    }
  }

  const portalHost =
    trigger.current?.closest('[role="dialog"], [role="alertdialog"]') ??
    document.body;
  if (presentation === "inline") {
    return (
      <div
        className="action-menu-inline"
        role="group"
        aria-label={contextLabel ? `${contextLabel}的操作` : "行操作"}
        aria-busy={pending || undefined}
      >
        {items.map((item) => {
          const props = {
            ref: (node: HTMLButtonElement | null) => {
              if (node) itemButtons.current.set(item.id, node);
              else itemButtons.current.delete(item.id);
            },
            disabled: item.disabled || pending || !surfaceActive,
            variant: "quiet" as const,
            className: "action-menu-inline__button",
            onClick: () => {
              void select(item);
            },
          };
          return (
            <Button
              key={item.id}
              {...props}
              data-action-tone={item.danger ? "danger" : "info"}
            >
              {item.label}
            </Button>
          );
        })}
        <Feedback error={error} />
      </div>
    );
  }
  return (
    <>
      <Tooltip content={label} disabled={visible || triggerVariant === "label"}>
        <Button
          ref={trigger}
          variant={triggerVariant === "icon" ? "quiet" : "secondary"}
          className={
            triggerVariant === "icon"
              ? "ui-icon-button action-menu-trigger"
              : "action-menu-trigger"
          }
          aria-label={label}
          id={`${id}-trigger`}
          aria-haspopup="menu"
          aria-expanded={visible}
          data-menu-open={visible ? "true" : undefined}
          aria-controls={visible ? `${id}-menu` : undefined}
          disabled={!items.length}
          onClick={() => (open ? closeMenu() : openMenu())}
          onKeyDown={(event) => {
            if (!surfaceActivity.current) return;
            if (open && event.key === "Escape") {
              event.preventDefault();
              event.stopPropagation();
              closeMenu();
              return;
            }
            if (open && event.key === "Tab") {
              closeMenu(false);
              return;
            }
            if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
            event.preventDefault();
            const focus = event.key === "ArrowUp" ? "last" : "first";
            if (!open) openMenu(focus);
            else {
              const enabled = Array.from(itemButtons.current.values()).filter(
                (button) => !button.disabled,
              );
              const target = focus === "last" ? enabled.at(-1) : enabled[0];
              (target ?? menu.current)?.focus();
            }
          }}
        >
          {triggerVariant === "icon" ? (
            (triggerIcon ?? <Ellipsis size={18} aria-hidden="true" />)
          ) : (
            <>
              {label}
              <ChevronDown size={14} aria-hidden="true" />
            </>
          )}
        </Button>
      </Tooltip>
      {surfaceActive &&
        painted &&
        createPortal(
          <div
            ref={menu}
            aria-hidden={!visible || undefined}
            id={`${id}-menu`}
            className="action-menu"
            role="menu"
            aria-labelledby={`${id}-trigger`}
            aria-describedby={contextLabel ? `${id}-context` : undefined}
            aria-busy={pending || undefined}
            tabIndex={-1}
            style={position}
            onKeyDown={handleKey}
          >
            {contextLabel && (
              <div
                id={`${id}-context`}
                className="action-menu__context"
                role="presentation"
              >
                {contextLabel}
              </div>
            )}
            {items.map((item, index) => (
              <div key={item.id} role="none">
                {index > 0 &&
                  (item.group !== items[index - 1].group ||
                    Boolean(item.danger) !==
                      Boolean(items[index - 1].danger)) && (
                    <div role="separator" className="action-menu__separator" />
                  )}
                <button
                  ref={(node) => {
                    if (node) itemButtons.current.set(item.id, node);
                    else itemButtons.current.delete(item.id);
                  }}
                  type="button"
                  role="menuitem"
                  aria-label={item.label}
                  className={`action-menu__item${item.danger ? " action-menu__item--danger" : ""}`}
                  disabled={item.disabled || pending}
                  aria-describedby={
                    item.description
                      ? `${id}-${item.id}-description`
                      : undefined
                  }
                  tabIndex={-1}
                  onClick={() => {
                    void select(item);
                  }}
                >
                  <span className="action-menu__icon" aria-hidden="true">
                    {item.icon}
                  </span>
                  <span className="action-menu__copy">
                    <span>{item.label}</span>
                    {item.description && (
                      <span
                        id={`${id}-${item.id}-description`}
                        className="action-menu__description"
                      >
                        {item.description}
                      </span>
                    )}
                  </span>
                </button>
              </div>
            ))}
            {pending && (
              <p className="action-menu__status" role="status">
                正在处理…
              </p>
            )}
            {error && <Feedback error={error} />}
          </div>,
          portalHost,
        )}
    </>
  );
}
