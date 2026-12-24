import { DiagnosticText } from "./DebugMode";
/** 为单一表单控件提供标签与辅助说明；复合字段由业务组件提供 fieldset。 */
import {
  Children,
  cloneElement,
  isValidElement,
  useId,
  type ReactNode,
} from "react";
import { HelpTip } from "./HelpTip";
export interface FieldProps {
  label: string;
  children: ReactNode;
  hint?: string;
  /** 参数解释；必填格式和验证错误仍使用可持续阅读的hint/error。 */
  help?: string;
  error?: string;
}
interface ControlAccessibility {
  id?: string;
  "aria-describedby"?: string;
  "aria-invalid"?: boolean;
}
export function Field({ label, children, hint, help, error }: FieldProps) {
  const generatedId = useId();
  const child =
    Children.count(children) === 1 &&
    isValidElement<ControlAccessibility>(children)
      ? children
      : null;
  const id = child?.props.id ?? generatedId;
  const description = [
    child?.props["aria-describedby"],
    hint ? `${generatedId}-hint` : "",
    error ? `${generatedId}-error` : "",
  ]
    .filter(Boolean)
    .join(" ");
  return (
    <div className="field">
      <div className="field__label">
        <label htmlFor={id}>{label}</label>
        {help && <HelpTip label={`了解${label}`}>{help}</HelpTip>}
      </div>
      {child
        ? cloneElement(child, {
            id,
            "aria-describedby": description || undefined,
            "aria-invalid": error ? true : child.props["aria-invalid"],
          })
        : children}
      {hint && <small id={`${generatedId}-hint`}>{hint}</small>}
      {error && (
        <small id={`${generatedId}-error`} className="field-error">
          <DiagnosticText value={error} />
        </small>
      )}
    </div>
  );
}
