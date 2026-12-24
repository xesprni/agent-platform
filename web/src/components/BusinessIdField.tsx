import { Reference } from "./DebugMode";
/** 业务 ID 的共享输入及完整值展示；权限、请求与来源继承由功能模块负责。 */
import { Field, Input } from "./ui";
import "./business-identity.css";

interface BusinessIdFieldProps {
  value: string;
  onChange: (value: string) => void;
  required?: boolean;
  disabled?: boolean;
  error?: string;
  help?: string;
}

export function BusinessIdField({
  value,
  onChange,
  required = true,
  disabled,
  error,
  help,
}: BusinessIdFieldProps) {
  return (
    <Field
      label="业务 ID"
      error={error}
      help={help ?? "订单号、申请单号等业务编号；同一编号可多次评估。"}
    >
      <Input
        required={required}
        disabled={disabled}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </Field>
  );
}

export function BusinessIdValue({
  value,
}: {
  value: string | null | undefined;
}) {
  return value ? (
    <code className="business-id-value">
      <Reference value={value} />
    </code>
  ) : (
    <span className="muted">未提供</span>
  );
}
