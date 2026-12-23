/** 只选一种第二因子；恢复码和OTP不写入URL或浏览器存储。 */
import { useState } from "react";
import { Field } from "../../components/Field";
import { Input } from "../../components/controls";
import { Select } from "../../components/Select";
import type { FactorInput } from "./contracts";
export function FactorFields({
  onChange,
  required = false,
}: {
  onChange: (value: FactorInput) => void;
  required?: boolean;
}) {
  const [mode, setMode] = useState("code");
  const [value, setValue] = useState("");
  return (
    <>
      <Field label="验证方式">
        <Select
          value={mode}
          onChange={(event) => {
            setMode(event.target.value);
            setValue("");
            onChange({});
          }}
        >
          <option value="code">验证器动态码</option>
          <option value="recovery_code">恢复码</option>
        </Select>
      </Field>
      <Field label={mode === "code" ? "动态码" : "恢复码"}>
        <Input
          autoComplete="one-time-code"
          inputMode={mode === "code" ? "numeric" : "text"}
          required={required}
          value={value}
          onChange={(event) => {
            setValue(event.target.value);
            onChange(
              mode === "code"
                ? { code: event.target.value }
                : { recovery_code: event.target.value },
            );
          }}
        />
      </Field>
    </>
  );
}
