/** 窗口为管理员声明的模型总容量；空值保持未知，不按模型名推断。 */
import { Field, Input } from "../../components/ui";
import { modelContextWindowLimits } from "../../api/generated/resourceDefaults";

export function ModelContextWindowField({
  value,
  onChange,
  label = "上下文窗口（token）",
}: {
  value: number | null | undefined;
  onChange: (value: number | null) => void;
  label?: string;
}) {
  return (
    <Field
      label={label}
      help="按服务提供方的实际窗口填写；留空表示未知，收到超窗错误时自动压缩后重试。"
    >
      <Input
        type="number"
        min={modelContextWindowLimits.minimum}
        max={Number.MAX_SAFE_INTEGER}
        step={1}
        value={value ?? ""}
        placeholder="未知（不预设窗口）"
        onChange={(event) =>
          onChange(
            event.target.value === "" ? null : Number(event.target.value),
          )
        }
      />
    </Field>
  );
}
