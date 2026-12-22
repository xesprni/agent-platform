/** 绑定只允许受限字段路径或固定值；不接受可执行表达式。 */
import { Field, Input, Select } from "../../../components/ui";
import {
  outputPathSchema,
  type OutputValue,
} from "../../../api/resultOutputContracts";
import { PolicyJsonEditor } from "../PolicyDraftInputs";
interface Props {
  label: string;
  value: OutputValue;
  disabled: boolean;
  onChange: (value: OutputValue) => void;
}
export function OutputValueEditor({ label, value, disabled, onChange }: Props) {
  const pathMode = "path" in value;
  return (
    <div className="output-binding">
      <Field label={`${label}来源`}>
        <Select
          disabled={disabled}
          value={pathMode ? "path" : "literal"}
          onChange={(event) =>
            onChange(
              event.target.value === "path"
                ? { path: "result" }
                : { literal: "" },
            )
          }
        >
          <option value="path">来源 / 结果字段</option>
          <option value="literal">固定值</option>
        </Select>
      </Field>
      {pathMode ? (
        <Field
          label={`${label}字段路径`}
          error={
            outputPathSchema.safeParse(value.path).success
              ? undefined
              : "使用 source、result 或 event 开头的字段路径。"
          }
          hint="例如 source.customer.id、result.score；数字下标可读取数组。"
        >
          <Input
            disabled={disabled}
            value={value.path}
            onChange={(event) => onChange({ path: event.target.value })}
          />
        </Field>
      ) : (
        <PolicyJsonEditor
          label={`${label}固定值（编辑 value）`}
          value={{ value: value.literal }}
          disabled={disabled}
          onApply={(document) => {
            if (!Object.hasOwn(document, "value"))
              throw new Error("必须包含 value 字段。");
            onChange({ literal: document.value });
          }}
        />
      )}
    </div>
  );
}
