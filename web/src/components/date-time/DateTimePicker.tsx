/** 受控日期时间输入与非模态日历；只修改调用方草稿，不发送业务请求。 */
import {
  forwardRef,
  useCallback,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { CalendarDays, X } from "lucide-react";
import { Button } from "../Button";
import { Input, type InputProps } from "../controls";
import { CalendarPanel } from "./CalendarPanel";
import { parseLocalDateTime } from "./localDateTime";
import { useDateTimePopover } from "./useDateTimePopover";
import "./date-time.css";

export interface DateTimePickerProps
  extends Omit<InputProps, "type" | "value" | "defaultValue" | "onChange"> {
  /** 本地时间文本，允许暂时无效；应用业务查询前仍需校验范围。 */
  value: string;
  onChange: (value: string) => void;
}

function validationMessage(value: string, skip: boolean): string {
  if (skip) return "";
  try {
    parseLocalDateTime(value);
    return "";
  } catch (cause) {
    return cause instanceof Error
      ? cause.message
      : "请输入有效的本地日期时间。";
  }
}

/** ref及Field注入属性落在真实Input；弹层草稿与已应用筛选严格分离。 */
export const DateTimePicker = forwardRef<HTMLInputElement, DateTimePickerProps>(
  function DateTimePicker(
    {
      value,
      onChange,
      disabled = false,
      readOnly = false,
      id: suppliedId,
      className = "",
      placeholder = "YYYY-MM-DD HH:mm",
      ...props
    },
    forwardedRef,
  ) {
    const generatedId = useId();
    const ariaLabel = props["aria-label"];
    const id = suppliedId ?? generatedId;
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
    } = useDateTimePopover({ disabled: disabled || readOnly, width: 336 });
    const input = useRef<HTMLInputElement | null>(null);
    const callbacks = useRef({ active, disabled, readOnly, onChange });
    callbacks.current = { active, disabled, readOnly, onChange };
    const [label, setLabel] = useState(props["aria-label"] ?? "日期时间");
    const previousValue = useRef(value);
    const titleId = `${id}-calendar-title`;
    const descriptionId = `${id}-calendar-description`;
    const popupId = `${id}-calendar`;

    const setInput = useCallback(
      (node: HTMLInputElement | null) => {
        input.current = node;
        // 受控值每次提交到DOM前更新有效性；父级拒绝onChange时不会留下错误的新值反馈。
        node?.setCustomValidity(validationMessage(value, disabled || readOnly));
        if (typeof forwardedRef === "function") forwardedRef(node);
        else if (forwardedRef) forwardedRef.current = node;
      },
      [forwardedRef, value, disabled, readOnly],
    );

    useLayoutEffect(() => {
      setLabel(
        ariaLabel ?? input.current?.labels?.[0]?.textContent ?? "日期时间",
      );
    }, [id, ariaLabel]);

    useLayoutEffect(() => {
      if (!active || disabled || readOnly || previousValue.current !== value)
        close(false);
      previousValue.current = value;
    }, [active, disabled, readOnly, value, close]);

    return (
      <span
        ref={root}
        className={`date-time-picker ${className}`}
        data-select-open={visible ? "true" : undefined}
        onKeyDown={(event) => {
          if (visible && event.key === "Escape") {
            event.preventDefault();
            event.stopPropagation();
            close();
          }
        }}
      >
        <Input
          {...props}
          ref={setInput}
          id={id}
          type="text"
          value={value}
          disabled={disabled}
          readOnly={readOnly}
          autoComplete={props.autoComplete ?? "off"}
          placeholder={placeholder}
          onChange={(event) => onChange(event.target.value)}
          onKeyDown={(event) => {
            props.onKeyDown?.(event);
            if (
              !event.defaultPrevented &&
              ((event.altKey && event.key === "ArrowDown") ||
                event.key === "F4")
            ) {
              event.preventDefault();
              show();
            }
          }}
        />
        <Button
          ref={trigger}
          className="ui-icon-button date-time-picker__trigger"
          title={`选择${label}`}
          aria-label={`选择${label}`}
          aria-haspopup="dialog"
          aria-expanded={visible}
          aria-controls={visible ? popupId : undefined}
          disabled={disabled || readOnly}
          onClick={() => (visible ? close() : show())}
        >
          <CalendarDays size={16} aria-hidden="true" />
        </Button>
        {value && (
          <Button
            className="ui-icon-button date-time-picker__clear"
            title={`清空${label}`}
            aria-label={`清空${label}`}
            disabled={disabled || readOnly}
            onClick={() => {
              close(false);
              onChange("");
              input.current?.focus();
            }}
          >
            <X size={14} aria-hidden="true" />
          </Button>
        )}
        {visible &&
          createPortal(
            <div
              ref={popup}
              id={popupId}
              role="dialog"
              aria-labelledby={titleId}
              aria-describedby={descriptionId}
              className="date-time-calendar"
              style={position}
              onKeyDown={popupKey}
              // 复用已有非模态浮层标记，让父模态先把Escape和Tab交还当前选择器。
              data-select-popup="date-time"
            >
              <CalendarPanel
                value={value}
                titleId={titleId}
                descriptionId={descriptionId}
                onCancel={() => close()}
                onConfirm={(next) => {
                  if (
                    !callbacks.current.active ||
                    callbacks.current.disabled ||
                    callbacks.current.readOnly ||
                    input.current?.matches(":disabled")
                  )
                    return;
                  callbacks.current.onChange(next);
                  close();
                }}
              />
            </div>,
            host,
          )}
      </span>
    );
  },
);
