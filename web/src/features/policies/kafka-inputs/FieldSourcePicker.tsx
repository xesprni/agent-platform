/** 字段选择显示服务端目录，手填仅用于精确数组位置等已声明路径。 */
import { Field, Input, Select } from "../../../components/ui";
import type { KafkaInputField } from "../../../api/kafkaInputContracts";
import { kafkaInputConstraints } from "../../../api/generated/kafkaInputConstraints";
import { KafkaInputEditorDefaults } from "./constants";
export function FieldSourcePicker({
  label,
  value,
  fields,
  disabled,
  allowRoot = false,
  onChange,
}: {
  label: string;
  value: string | undefined;
  fields: KafkaInputField[];
  disabled: boolean;
  allowRoot?: boolean;
  onChange: (value: string) => void;
}) {
  const root = KafkaInputEditorDefaults.rootOption;
  const options = fields.filter((field) => allowRoot || field.pointer !== "");
  const selected = fields.find((field) => field.pointer === value);
  return (
    <div className="kafka-input-source-field">
      <Field label={label} hint={selected?.description ?? undefined}>
        <Select
          searchable
          searchPlaceholder="搜索字段路径"
          disabled={disabled}
          value={allowRoot && value === "" ? root : (value ?? "")}
          onChange={(event) =>
            onChange(event.target.value === root ? "" : event.target.value)
          }
        >
          {(!allowRoot || value === undefined) && (
            <option value="">请选择消息字段</option>
          )}
          {value && !options.some((field) => field.pointer === value) && (
            <option value={value}>{value} · 自定义路径</option>
          )}
          {options.map((field) => (
            <option
              key={field.pointer}
              value={field.pointer === "" ? root : field.pointer}
            >
              {field.label || "整个消息正文"} · {field.types.join(" / ")} ·{" "}
              {field.required ? "必填" : "可选"}
            </option>
          ))}
        </Select>
      </Field>
      <Field label={`${label} 精确路径`}>
        <Input
          value={value ?? ""}
          disabled={disabled}
          placeholder="/order/amount"
          maxLength={kafkaInputConstraints.maxPathLength}
          onChange={(event) => onChange(event.target.value)}
        />
      </Field>
    </div>
  );
}
