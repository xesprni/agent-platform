/** 受控开关只发出下一状态意图，HTTP、确认、权威重读与结果未知均由业务层处理。 */
import {
  forwardRef,
  useId,
  useRef,
  type ButtonHTMLAttributes,
  type ReactNode,
} from "react";
import { LoaderCircle } from "lucide-react";
import "./choice-controls.css";

export interface ToggleProps
  extends Omit<
    ButtonHTMLAttributes<HTMLButtonElement>,
    "children" | "onChange"
  > {
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  label: ReactNode;
  description?: ReactNode;
  error?: string;
  pending?: boolean;
  stateLabel?: ReactNode;
  /** 目录行可隐藏重复的对象标签，读屏名称和状态文字仍保留。 */
  hideLabel?: boolean;
}

/** checked 始终来自调用方；pending/disabled 禁止重复意图，但不推断服务端已经切换。 */
export const Toggle = forwardRef<HTMLButtonElement, ToggleProps>(
  function Toggle(
    {
      checked,
      onCheckedChange,
      label,
      description,
      error,
      pending = false,
      stateLabel,
      hideLabel = false,
      disabled,
      className = "",
      onClick,
      id,
      ...props
    },
    ref,
  ) {
    const generatedId = useId();
    const controlId = id ?? generatedId;
    const intentInFlight = useRef(false);
    return (
      <div className={`toggle-field ${className}`}>
        <button
          {...props}
          ref={ref}
          id={controlId}
          type="button"
          role="switch"
          className="ui-toggle"
          aria-checked={checked}
          aria-busy={pending || undefined}
          aria-labelledby={
            props["aria-label"]
              ? undefined
              : (props["aria-labelledby"] ?? `${generatedId}-label`)
          }
          aria-describedby={
            [
              props["aria-describedby"],
              description ? `${generatedId}-description` : "",
              error ? `${generatedId}-error` : "",
            ]
              .filter(Boolean)
              .join(" ") || undefined
          }
          aria-invalid={error ? true : props["aria-invalid"]}
          disabled={disabled || pending}
          onClick={(event) => {
            if (
              intentInFlight.current ||
              event.currentTarget.matches(":disabled")
            )
              return;
            intentInFlight.current = true;
            try {
              onClick?.(event);
              if (!event.defaultPrevented && !disabled && !pending)
                onCheckedChange(!checked);
            } finally {
              // 只合并同轮重复/重入意图；跨轮请求锁与权威状态仍由业务 pending 管理。
              queueMicrotask(() => {
                intentInFlight.current = false;
              });
            }
          }}
        >
          <span className="ui-toggle__track" aria-hidden="true">
            <span className="ui-toggle__thumb" />
          </span>
          <span className="ui-toggle__state" aria-hidden="true">
            {stateLabel ?? (checked ? "启用" : "停用")}
          </span>
          {pending && (
            <LoaderCircle size={14} className="ui-spinner" aria-hidden="true" />
          )}
        </button>
        <div
          className={`toggle-field__content${hideLabel && !description && !error ? " sr-only" : ""}`}
        >
          <label
            id={`${generatedId}-label`}
            htmlFor={controlId}
            className={hideLabel ? "sr-only" : undefined}
          >
            {label}
          </label>
          {description && (
            <div
              id={`${generatedId}-description`}
              className="choice-row__description"
            >
              {description}
            </div>
          )}
          {error && (
            <div
              id={`${generatedId}-error`}
              className="field-error"
              role="alert"
            >
              {error}
            </div>
          )}
        </div>
      </div>
    );
  },
);

export const Switch = Toggle;
