/** 调用额度来自生成边界，空的可选采样参数不发送给模型。 */
import { Field, Input } from "../../../components/ui";
import { llmLimits } from "../../../api/generated/llmDefaults";
import type { PolicyLlmConfig } from "../../../api/llmContracts";
const labels: Record<keyof typeof llmLimits, string> = {
  request_timeout_seconds: "单次模型超时（秒）",
  timeout_seconds: "节点总超时（秒）",
  max_output_tokens: "单次输出 token",
  max_model_calls: "模型调用次数上限",
  max_tool_calls: "工具调用次数上限",
  max_tokens: "节点总 token 预算",
};
const budgetFields = Object.keys(llmLimits) as (keyof typeof llmLimits)[];
export function LlmBudgets({
  value,
  onChange,
  disabled,
}: {
  value: PolicyLlmConfig;
  onChange: (value: PolicyLlmConfig) => void;
  disabled: boolean;
}) {
  return (
    <>
      <div className="policy-llm-grid">
        {budgetFields.map((field) => (
          <Field
            key={field}
            label={labels[field]}
            error={
              field === "max_output_tokens" &&
              value.max_output_tokens > value.max_tokens
                ? "单次输出不能超过节点总 token 预算"
                : undefined
            }
          >
            <Input
              required
              disabled={disabled}
              type="number"
              min={llmLimits[field].minimum}
              max={llmLimits[field].maximum}
              step={1}
              value={value[field]}
              onChange={(event) =>
                onChange({ ...value, [field]: Number(event.target.value) })
              }
            />
          </Field>
        ))}
        <Field label="temperature（可空）">
          <Input
            disabled={disabled}
            type="number"
            min={0}
            max={2}
            step="any"
            value={value.temperature ?? ""}
            onChange={(event) =>
              onChange({
                ...value,
                temperature:
                  event.target.value === "" ? null : Number(event.target.value),
              })
            }
          />
        </Field>
        <Field label="top_p（可空）">
          <Input
            disabled={disabled}
            type="number"
            min={0}
            max={1}
            step="any"
            value={value.top_p ?? ""}
            onChange={(event) =>
              onChange({
                ...value,
                top_p:
                  event.target.value === "" ? null : Number(event.target.value),
              })
            }
          />
        </Field>
      </div>
      <p className="muted">
        总预算包含所有模型轮次和工具消息；usage
        未提供时记录为未知。超时或结果未知时不会自动重发已有外部调用。
      </p>
    </>
  );
}
