/** 策略级兜底编辑；本地开关与未应用文本不提前改写唯一 bundle 草稿。 */
import { useState } from "react";
import type { PolicyBundle } from "../../../api/contracts";
import { policyFallbackSchema } from "../../../api/policyFallbackContracts";
import {
  Button,
  Feedback,
  Field,
  Input,
  JsonDetails,
  JsonEditor,
  Toggle,
} from "../../../components/ui";
import { usePolicyInput } from "../PolicyDraftInputs";
import { FallbackResultPreview } from "./FallbackResultPreview";

interface PolicyFallbackEditorProps {
  bundle: PolicyBundle;
  disabled: boolean;
  onChange: (bundle: PolicyBundle) => void;
  validationError?: string;
}

export function PolicyFallbackEditor({
  bundle,
  disabled,
  onChange,
  validationError,
}: PolicyFallbackEditorProps) {
  const configured = bundle.fallback !== undefined;
  const [enabledDraft, setEnabledDraft] = useState<boolean | null>(null);
  const [jsonDirty, setJsonDirty] = useState(false);
  const [identityDraft, setIdentityDraft] = useState<string | null>(null);
  const savedIdentity = bundle.fallback?.business_id_field ?? "";
  const identityField = identityDraft ?? savedIdentity;
  const enabled = enabledDraft ?? configured;
  const pendingFields = jsonDirty || identityField !== savedIdentity;
  usePolicyInput(
    !disabled && (enabled !== configured || (enabled && pendingFields)),
  );
  const excludedTargets = (bundle.outputs ?? []).filter(
    (output) =>
      !output.statuses.includes("FAILED") ||
      !output.statuses.includes("TIMED_OUT"),
  );

  function clearFallback() {
    if (disabled) return;
    const next = { ...bundle };
    delete next.fallback;
    onChange(next);
    setIdentityDraft(null);
    setEnabledDraft(null);
  }

  return (
    <section className="form-stack" aria-label="策略执行兜底">
      <Toggle
        label="配置执行兜底"
        checked={enabled}
        disabled={disabled}
        onCheckedChange={setEnabledDraft}
        description="执行最终失败或超时时使用配置的兜底结果。"
      />
      <p className="muted">
        配置随策略版本发布，保留原失败状态和错误。规则未命中不增加特殊处理。
      </p>
      <div hidden={!enabled}>
        {enabled && (
          <FallbackResultPreview bundle={bundle} pending={pendingFields} />
        )}
        <div hidden={disabled}>
          <Field
            label="策略内部业务编号字段"
            help="可选。将本笔业务编号写入策略内部兜底结果。Kafka 消息中的字段路径由投递目标映射决定。"
          >
            <Input
              value={identityField}
              disabled={disabled || !enabled}
              onChange={(event) => setIdentityDraft(event.target.value)}
            />
          </Field>
          <JsonEditor
            label="固定兜底字段 JSON"
            value={bundle.fallback?.result ?? {}}
            disabled={disabled || !enabled}
            onDirtyChange={setJsonDirty}
            onApply={(result) => {
              if (disabled || !enabled) return false;
              const parsed = policyFallbackSchema.safeParse({
                result,
                ...(identityField ? { business_id_field: identityField } : {}),
              });
              if (!parsed.success)
                throw new Error(
                  parsed.error.issues.some(
                    (issue) => issue.path[0] === "business_id_field",
                  )
                    ? "策略内部业务编号字段须为合法字段名，且不能同时填写固定值。"
                    : "兜底结果必须为有效 JSON 对象，数值必须有限。",
                );
              onChange({ ...bundle, fallback: parsed.data });
              setIdentityDraft(null);
              setEnabledDraft(null);
            }}
          />
          <p className="muted">应用固定字段和业务编号绑定后，请保存草稿。</p>
        </div>
        <Feedback error={validationError} placement="inline" />
        <JsonDetails title="查看策略输出约束" value={bundle.output_schema} />
        <p>
          平台默认结果事件随兜底切换至 v2。自定义 Kafka 消息沿用该目标的正文
          Schema。
        </p>
        {excludedTargets.length > 0 && (
          <p role="status">
            以下目标未同时选择“失败”和“超时”，对应终态的兜底不会投递：
            {excludedTargets
              .map((output) => output.id || "未命名目标")
              .join("、")}
            。请在结果输出中检查运行终态筛选。
          </p>
        )}
        {!(bundle.outputs ?? []).length && (
          <p className="muted">
            当前策略未配置独立输出目标；只有已启用的既有 Kafka
            结果通道会按其范围投递。
          </p>
        )}
      </div>
      {!enabled && configured && (
        <Button disabled={disabled} onClick={clearFallback}>
          应用关闭兜底
        </Button>
      )}
    </section>
  );
}
