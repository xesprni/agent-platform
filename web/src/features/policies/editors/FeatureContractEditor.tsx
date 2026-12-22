import { PolicyJsonEditor } from "../PolicyDraftInputs";
/** 每个输出各有一份契约；结构化和高级编辑写入同一草稿，不生成第二保存路径。 */
import type { FeatureDefinition } from "../../../api/featureContracts";
import { featureDefinitionSchema } from "../../../api/featureContracts";
import {
  Disclosure,
  Button,
  Input,
  Select,
  Field,
} from "../../../components/ui";
import { FeatureTemporalEditor } from "./FeatureTemporalEditor";
interface FeatureContractEditorProps {
  names: string[];
  value: Record<string, FeatureDefinition>;
  source: boolean;
  bindings: string[];
  disabled: boolean;
  onChange: (features: Record<string, FeatureDefinition>) => void;
}
export function newFeatureDefinition(
  source: boolean,
  bindings: string[],
): FeatureDefinition {
  return {
    value_schema: {},
    unit: "",
    missing: "fail",
    window: { kind: "none" },
    freshness:
      !source && bindings.length === 0
        ? { kind: "not_applicable" }
        : { kind: "bounded", max_age_seconds: 0 },
    temporal: source
      ? {
          kind: "source",
          event_time_path: "",
          available_at_path: "",
          watermark_path: "",
        }
      : bindings.length
        ? { kind: "derived", from_bindings: bindings }
        : { kind: "constant" },
  };
}
export function FeatureContractEditor({
  names,
  value,
  source,
  bindings,
  disabled,
  onChange,
}: FeatureContractEditorProps) {
  return (
    <section className="policy-editor-section" aria-label="特征契约">
      <h3>特征契约 · v2</h3>
      <p className="muted">
        每项输出必须声明类型、单位、窗口、缺失策略和新鲜度。表单初值尚未验证；不会隐式补零或推断历史可用时间。
      </p>
      {names.map((name) => {
        const definition = value[name];
        if (!definition)
          return (
            <div key={name}>
              <p>{name} 尚无特征声明</p>
              <Button
                type="button"
                disabled={disabled}
                onClick={() =>
                  onChange({
                    ...value,
                    [name]: newFeatureDefinition(source, bindings),
                  })
                }
              >
                声明 {name}
              </Button>
            </div>
          );
        const update = (next: FeatureDefinition) =>
          onChange({ ...value, [name]: next });
        return (
          <div className="policy-editor-section" key={name}>
            <Disclosure
              title={`${name} · ${definition.unit || "待填写单位"}`}
              defaultOpen
            >
              <Field label={`${name} 特征类型`}>
                <Select
                  disabled={disabled}
                  value={
                    typeof definition.value_schema.type === "string"
                      ? definition.value_schema.type
                      : ""
                  }
                  onChange={(event) =>
                    update({
                      ...definition,
                      value_schema: {
                        ...definition.value_schema,
                        type: event.target.value,
                      },
                    })
                  }
                >
                  <option value="">选择类型</option>
                  {[
                    "string",
                    "integer",
                    "number",
                    "boolean",
                    "object",
                    "array",
                  ].map((type) => (
                    <option key={type}>{type}</option>
                  ))}
                </Select>
              </Field>
              <Field label={`${name} 单位`}>
                <Input
                  disabled={disabled}
                  value={definition.unit}
                  placeholder="count / CNY / 1"
                  onChange={(event) =>
                    update({ ...definition, unit: event.target.value })
                  }
                />
              </Field>
              <Field label={`${name} 缺失策略`}>
                <Select
                  disabled={disabled}
                  value={definition.missing}
                  onChange={(event) => {
                    const missing = event.target.value;
                    if (missing === "fail" || missing === "allow_null")
                      update({ ...definition, missing });
                  }}
                >
                  <option value="fail">缺失时阻止消费</option>
                  <option value="allow_null">缺失传 null，保留缺失证据</option>
                </Select>
              </Field>
              {!source && (
                <Button
                  type="button"
                  disabled={disabled}
                  onClick={() =>
                    update({
                      ...definition,
                      temporal: bindings.length
                        ? { kind: "derived", from_bindings: bindings }
                        : { kind: "constant" },
                      freshness: bindings.length
                        ? {
                            kind: "bounded",
                            max_age_seconds:
                              definition.freshness.kind === "bounded"
                                ? definition.freshness.max_age_seconds
                                : 0,
                          }
                        : { kind: "not_applicable" },
                      window: bindings.length
                        ? definition.window
                        : { kind: "none" },
                    })
                  }
                >
                  同步当前输入来源
                </Button>
              )}
              <FeatureTemporalEditor
                name={name}
                value={definition}
                disabled={disabled}
                onChange={update}
              />
              <Disclosure title="类型约束与高级契约">
                <PolicyJsonEditor
                  label={`${name} 值类型约束`}
                  value={definition.value_schema}
                  disabled={disabled}
                  onApply={(value_schema) =>
                    update({ ...definition, value_schema })
                  }
                />
                <PolicyJsonEditor
                  label={`${name} 完整特征声明`}
                  value={definition}
                  disabled={disabled}
                  onApply={(next) =>
                    update(featureDefinitionSchema.parse(next))
                  }
                />
              </Disclosure>
            </Disclosure>
          </div>
        );
      })}
      {Object.keys(value)
        .filter((name) => !names.includes(name))
        .map((name) => (
          <p key={name} role="alert">
            {name} 已无对应输出。
            <Button
              type="button"
              disabled={disabled}
              onClick={() => {
                const next = { ...value };
                delete next[name];
                onChange(next);
              }}
            >
              删除失联声明
            </Button>
          </p>
        ))}
    </section>
  );
}
