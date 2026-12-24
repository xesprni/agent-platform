/** 质量状态和决策结论分离；这里仅编辑后端已有的必需性、新鲜度和水位契约。 */
import { type QualityPolicy } from "../../../api/contracts";
import {
  Disclosure,
  ChoiceRow,
  Input,
  Select,
  Field,
} from "../../../components/ui";
export function QualityEditor({
  value,
  onChange,
  disabled,
  featureMode = false,
  liveLookup = false,
  executionOnly = false,
}: {
  value: QualityPolicy;
  onChange: (value: QualityPolicy) => void;
  disabled: boolean;
  featureMode?: boolean;
  liveLookup?: boolean;
  executionOnly?: boolean;
}) {
  return (
    <div className="policy-editor-section">
      <Disclosure title="数据质量要求">
        <Field
          label={
            featureMode || liveLookup || executionOnly
              ? "节点必需性"
              : "缺失数据处理"
          }
        >
          <Select
            disabled={disabled}
            value={value.required === false ? "optional" : "required"}
            onChange={(event) =>
              onChange({
                ...value,
                required: event.target.value === "required",
              })
            }
          >
            <option value="required">必需：缺失时阻止正常结果</option>
            <option value="optional">允许缺失：保留质量状态</option>
          </Select>
        </Field>
        {executionOnly ? (
          <p className="muted">
            模型、工具调用或输出校验失败会保留不可用状态；允许缺失不会将失败转换为成功结果。
          </p>
        ) : liveLookup ? (
          <p className="muted">
            名单读取当前修订，到期由成员有效期校验；正常未命中仍为成功查询。查询错误不能转换为未命中。
          </p>
        ) : featureMode ? (
          <p className="muted">
            缺失、新鲜度和水位在各特征声明中配置；可选节点仍不能把类型或来源错误转为
            null。
          </p>
        ) : (
          <>
            <Field label="最大数据年龄（秒，留空不限制）">
              <Input
                type="number"
                min={0}
                max={31536000}
                disabled={disabled}
                value={value.max_age_seconds ?? ""}
                onChange={(event) =>
                  onChange({
                    ...value,
                    max_age_seconds:
                      event.target.value === ""
                        ? null
                        : Number(event.target.value),
                  })
                }
              />
            </Field>
            <Field label="水位字段路径">
              <Input
                disabled={disabled}
                value={value.watermark_path ?? ""}
                placeholder="rows.0.updated_at"
                onChange={(event) =>
                  onChange({
                    ...value,
                    watermark_path: event.target.value || null,
                  })
                }
              />
            </Field>
            <ChoiceRow
              label="必须包含来源水位"
              disabled={disabled}
              checked={value.require_watermark ?? false}
              onChange={(event) =>
                onChange({
                  ...value,
                  require_watermark: event.target.checked,
                })
              }
            />
          </>
        )}
      </Disclosure>
    </div>
  );
}
