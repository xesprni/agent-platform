/** 复合选择项统一控制位与文字列；独立尾部可放操作，不进入标签的点击语义。 */
import { forwardRef, useId, type ReactNode } from "react";
import { Checkbox, type CheckboxProps } from "./controls";
import "./choice-controls.css";

export interface ChoiceRowProps extends Omit<CheckboxProps, "label"> {
  label: ReactNode;
  description?: ReactNode;
  error?: string;
  trailing?: ReactNode;
}

/** 保留原生 checkbox 事件、ref 和表单约束；description/error 关联到同一控制位。 */
export const ChoiceRow = forwardRef<HTMLInputElement, ChoiceRowProps>(
  function ChoiceRow(
    { label, description, error, trailing, className = "", id, ...props },
    ref,
  ) {
    const generatedId = useId();
    const controlId = id ?? generatedId;
    const describedBy = [
      props["aria-describedby"],
      description ? `${generatedId}-description` : "",
      error ? `${generatedId}-error` : "",
    ]
      .filter(Boolean)
      .join(" ");
    return (
      <div className={`choice-row ${className}`}>
        <Checkbox
          {...props}
          ref={ref}
          id={controlId}
          className="choice-row__control"
          aria-describedby={describedBy || undefined}
          aria-invalid={error ? true : props["aria-invalid"]}
        />
        <div className="choice-row__content">
          <label className="choice-row__label" htmlFor={controlId}>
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
        {trailing && <div className="choice-row__trailing">{trailing}</div>}
      </div>
    );
  },
);
