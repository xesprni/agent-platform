/** 策略创建时声明检查要求；创建后固定，防止临近发布临时降低门禁。 */
import {
  checkRequirementsSchema,
  type CheckRequirements,
} from "../../api/contracts";
import { Disclosure, ChoiceRow, Input, Field } from "../../components/ui";
import { PolicyJsonEditor as JsonEditor } from "./PolicyDraftInputs";
import { businessIdSchema } from "../../api/businessIdentity";
export function defaultCheckRequirements(): CheckRequirements {
  return {
    fixed_samples_required: false,
    historical_replay_required: false,
    fixed_samples: [],
    minimum_replay_samples: 1,
    minimum_replay_coverage: 1,
  };
}
export function CheckRequirementsForm({
  value,
  onChange,
  onDirtyChange,
}: {
  onDirtyChange?: (dirty: boolean) => void;
  value: CheckRequirements;
  onChange: (value: CheckRequirements) => void;
}) {
  return (
    <Disclosure title="发布检查要求（创建后固定）">
      <div className="form-stack">
        <ChoiceRow
          label="必须通过全部固定样例"
          description="创建后固定；送审和发布由服务端检查。"
          checked={value.fixed_samples_required}
          onChange={(event) =>
            onChange({
              ...value,
              fixed_samples_required: event.target.checked,
            })
          }
        />
        <ChoiceRow
          label="必须提供历史快照回放"
          description="使用固定历史输入复核，不能代替真实标签。"
          checked={value.historical_replay_required}
          onChange={(event) =>
            onChange({
              ...value,
              historical_replay_required: event.target.checked,
            })
          }
        />
        <Field label="历史最少样本数">
          <Input
            type="number"
            min="1"
            value={value.minimum_replay_samples}
            onChange={(event) =>
              onChange({
                ...value,
                minimum_replay_samples: Number(event.target.value),
              })
            }
          />
        </Field>
        <Field label="历史最低覆盖率（0–1）">
          <Input
            type="number"
            min="0"
            max="1"
            step="0.01"
            value={value.minimum_replay_coverage}
            onChange={(event) =>
              onChange({
                ...value,
                minimum_replay_coverage: Number(event.target.value),
              })
            }
          />
        </Field>
        <JsonEditor
          onDirtyChange={onDirtyChange}
          label="固定样例（{samples:[{id,inputs,expected_result}]}）"
          value={{ samples: value.fixed_samples }}
          onApply={(data) => {
            const samples = checkRequirementsSchema.shape.fixed_samples.parse(
              data.samples,
            );
            for (const sample of samples) {
              if (
                !businessIdSchema.safeParse(sample.inputs.business_id).success
              )
                throw new Error(
                  `固定样例 ${sample.id} 的 inputs 必须包含有效 business_id。`,
                );
            }
            onChange({
              ...value,
              fixed_samples: samples,
            });
          }}
        />
        <p className="muted">
          默认要求编译通过。额外必需项将在服务端阻断送审与发布，旧规则结论不能代替真实标签。
          每个固定样例的 inputs 必须包含明确的 business_id，运行时沿用该编号。
        </p>
      </div>
    </Disclosure>
  );
}
