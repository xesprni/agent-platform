/** 单点及范围选择器共用非模态浮层生命周期，不复制监听、定位或焦点规则。 */
import {
  useCallback,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";
import { useOverlayActivity } from "../overlay/ModalSurface";
import {
  positionPopup,
  observePopupViewport,
  reusePosition,
} from "../popupPosition";

class PopoverLayout {
  static readonly maxHeight = 720;
  static readonly focusable =
    'button:not(:disabled),input:not(:disabled),[tabindex="0"]';
}

export function useDateTimePopover({
  disabled,
  width,
  fillHeightOnNarrow = false,
}: {
  disabled: boolean;
  width: number;
  fillHeightOnNarrow?: boolean;
}) {
  const root = useRef<HTMLSpanElement>(null);
  const trigger = useRef<HTMLButtonElement | null>(null);
  const popup = useRef<HTMLDivElement>(null);
  const active = useOverlayActivity();
  const activity = useRef(active);
  activity.current = active;
  const [open, setOpen] = useState(false);
  const [position, setPosition] = useState({
    transformOrigin: "",
    top: 0,
    left: 0,
    width,
    maxHeight: PopoverLayout.maxHeight,
  });
  const visible = open && active && !disabled;
  const close = useCallback((restore = true) => {
    if (restore && activity.current) trigger.current?.focus();
    setOpen(false);
  }, []);
  function show() {
    if (activity.current && !disabled && !trigger.current?.matches(":disabled"))
      setOpen(true);
  }

  useLayoutEffect(() => {
    if (!active || disabled) setOpen(false);
  }, [active, disabled]);
  useLayoutEffect(() => {
    if (!visible || !root.current?.closest("fieldset")) return;
    const observer = new MutationObserver(() => {
      if (trigger.current?.matches(":disabled")) setOpen(false);
    });
    let ancestor = root.current?.parentElement;
    while (ancestor) {
      if (ancestor instanceof HTMLFieldSetElement)
        observer.observe(ancestor, {
          attributes: true,
          attributeFilter: ["disabled"],
        });
      ancestor = ancestor.parentElement;
    }
    return () => observer.disconnect();
  }, [visible]);
  useLayoutEffect(() => {
    if (!visible) return;
    function reposition() {
      const fillHeight = fillHeightOnNarrow && window.innerWidth <= 700;
      if (root.current && popup.current)
        setPosition(
          reusePosition(
            positionPopup({
              trigger: root.current,
              popup: popup.current,
              width,
              maxHeight: fillHeight
                ? Number.POSITIVE_INFINITY
                : PopoverLayout.maxHeight,
              fillHeight,
            }),
          ),
        );
    }
    function outside(event: Event) {
      if (
        event.target instanceof Node &&
        !root.current?.contains(event.target) &&
        !popup.current?.contains(event.target)
      )
        close(false);
    }
    reposition();
    document.addEventListener("pointerdown", outside);
    document.addEventListener("focusin", outside);
    const stopViewport = observePopupViewport(popup.current, reposition);
    const observer =
      typeof ResizeObserver === "undefined"
        ? null
        : new ResizeObserver(reposition);
    if (root.current) observer?.observe(root.current);
    if (popup.current) observer?.observe(popup.current);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("focusin", outside);
      stopViewport();
      observer?.disconnect();
    };
  }, [visible, width, close, fillHeightOnNarrow]);

  function popupKey(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      close();
    } else if (event.key === "Tab") {
      const controls = Array.from(
        popup.current?.querySelectorAll<HTMLElement>(PopoverLayout.focusable) ??
          [],
      ).filter((element) => element.tabIndex >= 0);
      if (
        (event.shiftKey && event.target === controls[0]) ||
        (!event.shiftKey && event.target === controls.at(-1))
      )
        close();
    } else if (event.key === "Enter") {
      // Portal仍沿React树冒泡；内部时间输入不能触发外层筛选表单提交。
      if (event.target instanceof HTMLInputElement) event.preventDefault();
      event.stopPropagation();
    }
  }
  const host =
    root.current?.closest('[role="dialog"], [role="alertdialog"]') ??
    document.body;
  return {
    root,
    trigger,
    popup,
    active,
    visible,
    position,
    show,
    close,
    popupKey,
    host,
  };
}
