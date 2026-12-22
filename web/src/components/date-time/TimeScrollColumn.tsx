/** 有界时间滚动列；滚轮、触摸滚动、点击和键盘共用同一受控选择。 */
import { useId, useLayoutEffect, useRef, type KeyboardEvent } from "react";

interface TimeScrollColumnProps {
  label: string;
  count: number;
  value: number;
  onChange: (value: number) => void;
}

class TimeScrollLayout {
  static readonly rowHeight = 28;
  static readonly pageStep = 5;
}

export function TimeScrollColumn({
  label,
  count,
  value,
  onChange,
}: TimeScrollColumnProps) {
  const id = useId();
  const list = useRef<HTMLDivElement>(null);
  const state = useRef({ value, count, onChange });
  state.current = { value, count, onChange };
  function rowHeight(): number {
    return (
      list.current
        ?.querySelector<HTMLElement>('[role="option"]')
        ?.getBoundingClientRect().height || TimeScrollLayout.rowHeight
    );
  }
  function choose(next: number) {
    const bounded = Math.min(state.current.count - 1, Math.max(0, next));
    if (bounded !== state.current.value) state.current.onChange(bounded);
  }
  useLayoutEffect(() => {
    if (list.current) list.current.scrollTop = value * rowHeight();
  }, [value]);
  useLayoutEffect(() => {
    const element = list.current;
    if (!element) return;
    function wheel(event: WheelEvent) {
      if (!event.deltaY) return;
      // 原生非被动监听只拦本列滚轮，避免值变更同时把外层工作区卷走。
      event.preventDefault();
      event.stopPropagation();
      choose(state.current.value + Math.sign(event.deltaY));
    }
    element.addEventListener("wheel", wheel, { passive: false });
    return () => element.removeEventListener("wheel", wheel);
  }, []);
  function key(event: KeyboardEvent<HTMLDivElement>) {
    let next: number | undefined;
    if (event.key === "ArrowDown" || event.key === "ArrowUp")
      next = value + (event.key === "ArrowDown" ? 1 : -1);
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = count - 1;
    else if (event.key === "PageDown" || event.key === "PageUp")
      next =
        value +
        (event.key === "PageDown"
          ? TimeScrollLayout.pageStep
          : -TimeScrollLayout.pageStep);
    if (next !== undefined) {
      event.preventDefault();
      event.stopPropagation();
      choose(next);
    }
  }
  return (
    <div className="date-time-scroll-column">
      <span id={`${id}-label`}>{label.replace(/开始|结束/g, "")}</span>
      <div
        ref={list}
        role="listbox"
        tabIndex={0}
        aria-label={label}
        aria-activedescendant={`${id}-${value}`}
        className="date-time-scroll-column__list"
        onKeyDown={key}
        onScroll={() => {
          if (list.current)
            choose(Math.round(list.current.scrollTop / rowHeight()));
        }}
      >
        {Array.from({ length: count }, (_, index) => (
          <div
            key={index}
            id={`${id}-${index}`}
            role="option"
            aria-selected={index === value}
            className={`date-time-scroll-column__option${index === value ? " date-time-scroll-column__option--selected" : ""}`}
            onPointerDown={(event) => {
              if (event.pointerType !== "touch") event.preventDefault();
              list.current?.focus();
            }}
            onClick={() => choose(index)}
          >
            {String(index).padStart(2, "0")}
          </div>
        ))}
      </div>
    </div>
  );
}
