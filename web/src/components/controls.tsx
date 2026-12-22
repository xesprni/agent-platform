/** 输入控件只封装样式与可访问性，受控值和业务校验由调用方拥有。 */
import {
  forwardRef,
  useCallback,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ForwardedRef,
  type InputHTMLAttributes,
  type ReactNode,
  type TextareaHTMLAttributes,
} from "react";
import { focusInvalidControl } from "./validation";

function constraintMessage(
  control: HTMLInputElement | HTMLTextAreaElement,
): string {
  if (control.validity.customError) return control.validationMessage;
  if (control.validity.valueMissing) return "请填写此字段。";
  if (control.validity.typeMismatch) return "请输入有效格式。";
  if (control.validity.patternMismatch)
    return "输入不符合要求的格式，请检查字段说明。";
  if (control.validity.tooShort)
    return `请至少输入 ${control.minLength} 个字符。`;
  if (control.validity.tooLong) return `最多输入 ${control.maxLength} 个字符。`;
  if (control instanceof HTMLInputElement) {
    if (control.validity.rangeUnderflow) return `输入不能小于 ${control.min}。`;
    if (control.validity.rangeOverflow) return `输入不能大于 ${control.max}。`;
    if (control.validity.stepMismatch) return "请输入符合步长要求的数值。";
  }
  return "输入无效，请检查后重试。";
}

type ConstraintOptions = Pick<
  InputHTMLAttributes<HTMLInputElement>,
  | "value"
  | "required"
  | "disabled"
  | "readOnly"
  | "type"
  | "pattern"
  | "min"
  | "max"
  | "step"
  | "minLength"
  | "maxLength"
>;

/** 约束反馈跟随实际 DOM 值与约束更新，父级重置不能遗留旧错误。 */
function useConstraintFeedback<
  Control extends HTMLInputElement | HTMLTextAreaElement,
>(forwardedRef: ForwardedRef<Control>, options: ConstraintOptions) {
  const control = useRef<Control | null>(null);
  const [error, setError] = useState("");
  const ref = useCallback(
    (node: Control | null) => {
      control.current = node;
      if (typeof forwardedRef === "function") forwardedRef(node);
      else if (forwardedRef) forwardedRef.current = node;
    },
    [forwardedRef],
  );
  useLayoutEffect(() => {
    if (!error || !control.current) return;
    setError(
      control.current.validity.valid || !control.current.willValidate
        ? ""
        : constraintMessage(control.current),
    );
  }, [
    error,
    options.value,
    options.required,
    options.disabled,
    options.readOnly,
    options.type,
    options.pattern,
    options.min,
    options.max,
    options.step,
    options.minLength,
    options.maxLength,
  ]);
  return { ref, error, setError };
}

export type ControlSize = "small" | "medium" | "large";
export interface InputProps extends InputHTMLAttributes<HTMLInputElement> {
  controlSize?: ControlSize;
}

/** 单行输入保留原生事件、ref 和表单属性；日期时间使用文本及明确格式说明。 */
export const Input = forwardRef<HTMLInputElement, InputProps>(function Input(
  { controlSize = "small", className = "", ...props },
  ref,
) {
  const errorId = useId();
  const {
    ref: controlRef,
    error,
    setError,
  } = useConstraintFeedback(ref, props);
  return (
    <span className="ui-input-shell">
      <input
        {...props}
        ref={controlRef}
        className={`ui-input ui-control--${controlSize} ${className}`}
        aria-invalid={error ? true : props["aria-invalid"]}
        aria-describedby={
          [props["aria-describedby"], error ? errorId : ""]
            .filter(Boolean)
            .join(" ") || undefined
        }
        onInvalid={(event) => {
          event.preventDefault();
          props.onInvalid?.(event);
          setError(constraintMessage(event.currentTarget));
          focusInvalidControl(event.currentTarget);
        }}
        onChange={(event) => {
          props.onChange?.(event);
          if (error && props.value === undefined)
            setError(
              event.currentTarget.validity.valid
                ? ""
                : constraintMessage(event.currentTarget),
            );
        }}
      />
      {error && (
        <span id={errorId} className="field-error" role="alert">
          {error}
        </span>
      )}
    </span>
  );
});

export interface TextareaProps
  extends TextareaHTMLAttributes<HTMLTextAreaElement> {
  controlSize?: ControlSize;
}

/** 多行输入不持有第二份草稿，卸载与取消仍由所在任务管理。 */
export const Textarea = forwardRef<HTMLTextAreaElement, TextareaProps>(
  function Textarea({ controlSize = "small", className = "", ...props }, ref) {
    const errorId = useId();
    const {
      ref: controlRef,
      error,
      setError,
    } = useConstraintFeedback(ref, props);
    return (
      <span className="ui-input-shell">
        <textarea
          {...props}
          ref={controlRef}
          className={`ui-textarea ui-control--${controlSize} ${className}`}
          aria-invalid={error ? true : props["aria-invalid"]}
          aria-describedby={
            [props["aria-describedby"], error ? errorId : ""]
              .filter(Boolean)
              .join(" ") || undefined
          }
          onInvalid={(event) => {
            event.preventDefault();
            props.onInvalid?.(event);
            setError(constraintMessage(event.currentTarget));
            focusInvalidControl(event.currentTarget);
          }}
          onChange={(event) => {
            props.onChange?.(event);
            if (error && props.value === undefined)
              setError(
                event.currentTarget.validity.valid
                  ? ""
                  : constraintMessage(event.currentTarget),
              );
          }}
        />
        {error && (
          <span id={errorId} className="field-error" role="alert">
            {error}
          </span>
        )}
      </span>
    );
  },
);

export interface CheckboxProps
  extends Omit<InputHTMLAttributes<HTMLInputElement>, "type"> {
  label?: ReactNode;
}

/** 可选内置标签；已有外层 label 时不传 label，避免嵌套标签。 */
export const Checkbox = forwardRef<HTMLInputElement, CheckboxProps>(
  function Checkbox({ label, className = "", ...props }, ref) {
    const control = (
      <input
        {...props}
        ref={ref}
        type="checkbox"
        className={`ui-checkbox ${className}`}
      />
    );
    return label ? (
      <label className="ui-checkbox-label">
        {control}
        <span>{label}</span>
      </label>
    ) : (
      control
    );
  },
);
