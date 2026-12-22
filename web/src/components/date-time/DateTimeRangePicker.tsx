/** 单一范围触发器；一个下拉面板统一编辑起止，不在页面拼接两个日期弹层。 */
import {
  forwardRef,
  useCallback,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { CalendarDays, ChevronDown, X } from "lucide-react";
import { Button, type ButtonProps } from "../Button";
import {
  RangeCalendarPanel,
  type DateTimeRangeValidator,
  type DateTimeRangeValue,
} from "./RangeCalendarPanel";
import { useDateTimePopover } from "./useDateTimePopover";
import { formatLocalDateTime, parseLocalDateTime } from "./localDateTime";
import "./date-time.css";

export type {
  DateTimeRangeValue,
  DateTimeRangeValidator,
} from "./RangeCalendarPanel";
export interface DateTimeRangePickerProps
  extends Omit<
    ButtonProps,
    "value" | "onChange" | "children" | "type" | "onClick"
  > {
  value: DateTimeRangeValue;
  onChange: (value: DateTimeRangeValue) => void;
  /** 跨时区旧链接由业务保留原始ISO，该校验可提供完整时刻的范围顺序。 */
  validateRange?: DateTimeRangeValidator;
  readOnly?: boolean;
  placeholder?: string;
}

/** 触发器收紧到秒级显示；原始候选和小数精度仍完整保留，非法原文不被格式化吞掉。 */
function rangeEndpointSummary(value: string): string {
  try {
    const date = parseLocalDateTime(value);
    return date ? formatLocalDateTime(date, "") : "";
  } catch {
    return value;
  }
}

export const DateTimeRangePicker = forwardRef<
  HTMLButtonElement,
  DateTimeRangePickerProps
>(function DateTimeRangePicker(
  {
    value,
    onChange,
    validateRange,
    readOnly = false,
    disabled = false,
    placeholder = "选择日期时间范围",
    id: suppliedId,
    className = "",
    ...props
  },
  forwardedRef,
) {
  const generatedId = useId();
  const id = suppliedId ?? generatedId;
  const ariaLabel = props["aria-label"];
  const [label, setLabel] = useState(ariaLabel ?? "时间范围");
  const {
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
  } = useDateTimePopover({
    disabled: disabled || readOnly,
    width: 520,
    fillHeightOnNarrow: true,
  });
  const previous = useRef(value);
  const callbacks = useRef({ active, disabled, readOnly, onChange });
  callbacks.current = { active, disabled, readOnly, onChange };
  const setTrigger = useCallback(
    (node: HTMLButtonElement | null) => {
      trigger.current = node;
      if (typeof forwardedRef === "function") forwardedRef(node);
      else if (forwardedRef) forwardedRef.current = node;
    },
    [forwardedRef, trigger],
  );
  useLayoutEffect(() => {
    if (
      previous.current.start !== value.start ||
      previous.current.end !== value.end
    )
      close(false);
    previous.current = value;
  }, [value, close]);
  useLayoutEffect(() => {
    setLabel(
      ariaLabel ?? trigger.current?.labels?.[0]?.textContent ?? "时间范围",
    );
  }, [id, ariaLabel, trigger]);
  const startSummary = rangeEndpointSummary(value.start);
  const endSummary = rangeEndpointSummary(value.end);
  const summary =
    startSummary || endSummary
      ? `${startSummary || "不限开始"} → ${endSummary || "不限结束"}`
      : placeholder;
  function commit(next: DateTimeRangeValue) {
    if (
      !callbacks.current.active ||
      callbacks.current.disabled ||
      callbacks.current.readOnly ||
      trigger.current?.matches(":disabled")
    )
      return;
    callbacks.current.onChange(next);
    close();
  }
  return (
    <span
      ref={root}
      className="date-time-range-picker"
      data-select-open={visible ? "true" : undefined}
    >
      <Button
        {...props}
        ref={setTrigger}
        id={id}
        disabled={disabled || readOnly}
        className={`date-time-range-picker__trigger${value.start || value.end ? " date-time-range-picker__trigger--has-value" : ""} ${className}`}
        aria-haspopup="dialog"
        aria-expanded={visible}
        aria-controls={visible ? `${id}-popup` : undefined}
        onClick={() => (visible ? close() : show())}
        onKeyDown={(event) => {
          props.onKeyDown?.(event);
          if (visible && event.key === "Escape") {
            event.preventDefault();
            event.stopPropagation();
            close();
          } else if (
            !event.defaultPrevented &&
            event.altKey &&
            event.key === "ArrowDown"
          ) {
            event.preventDefault();
            show();
          }
        }}
      >
        <CalendarDays size={15} aria-hidden="true" />
        <span
          className={
            !value.start && !value.end
              ? "date-time-range-picker__placeholder"
              : undefined
          }
        >
          {summary}
        </span>
        <ChevronDown size={14} aria-hidden="true" />
      </Button>
      {(value.start || value.end) && (
        <Button
          className="ui-icon-button date-time-range-picker__clear"
          variant="quiet"
          title={`清空${label}`}
          aria-label={`清空${label}`}
          disabled={disabled || readOnly}
          onClick={() => commit({ start: "", end: "" })}
        >
          <X size={14} aria-hidden="true" />
        </Button>
      )}
      {visible &&
        createPortal(
          <div
            ref={popup}
            id={`${id}-popup`}
            role="dialog"
            aria-label="选择时间范围"
            className="date-time-calendar date-time-calendar--range"
            style={position}
            data-select-popup="date-time-range"
            onKeyDown={popupKey}
          >
            <RangeCalendarPanel
              value={value}
              validateRange={validateRange}
              id={id}
              onCancel={() => close()}
              onClear={() => commit({ start: "", end: "" })}
              onConfirm={commit}
            />
          </div>,
          host,
        )}
    </span>
  );
});
