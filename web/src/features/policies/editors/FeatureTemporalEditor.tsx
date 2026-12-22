/** 来源时钟与统计窗口分开编辑；派生来源只读，不将采集时刻当作历史可用时刻。 */
import type { FeatureDefinition } from "../../../api/featureContracts";
import { Input, Select, Field } from "../../../components/ui";
export class FeatureFormLimits {
  static readonly maxSeconds = 31536000;
  static readonly initialWindowSeconds = 3600;
}
interface FeatureTemporalEditorProps {
  name: string;
  value: FeatureDefinition;
  disabled: boolean;
  onChange: (next: FeatureDefinition) => void;
}
export function FeatureTemporalEditor({
  name,
  value,
  disabled,
  onChange,
}: FeatureTemporalEditorProps) {
  const temporal = value.temporal;
  return (
    <>
      <Field label={`${name} 统计窗口`}>
        <Select
          disabled={disabled || temporal.kind === "constant"}
          value={value.window.kind}
          onChange={(event) =>
            onChange({
              ...value,
              temporal:
                event.target.value === "none" && temporal.kind === "source"
                  ? {
                      ...temporal,
                      window_start_path: null,
                      window_end_path: null,
                    }
                  : temporal,
              window:
                event.target.value === "rolling"
                  ? {
                      kind: "rolling",
                      duration_seconds: FeatureFormLimits.initialWindowSeconds,
                      end_offset_seconds: 0,
                    }
                  : { kind: "none" },
            })
          }
        >
          <option value="none">无统计窗口</option>
          <option value="rolling">UTC 滚动窗口</option>
        </Select>
      </Field>
      {value.window.kind === "rolling" && (
        <>
          <Field label={`${name} 窗口长度（秒）`}>
            <Input
              type="number"
              min={1}
              max={FeatureFormLimits.maxSeconds}
              disabled={disabled}
              value={value.window.duration_seconds}
              onChange={(event) => {
                if (value.window.kind === "rolling")
                  onChange({
                    ...value,
                    window: {
                      ...value.window,
                      duration_seconds: Number(event.target.value),
                    },
                  });
              }}
            />
          </Field>
          <Field label={`${name} 窗口结束偏移（秒）`}>
            <Input
              type="number"
              min={0}
              max={FeatureFormLimits.maxSeconds}
              disabled={disabled}
              value={value.window.end_offset_seconds}
              onChange={(event) => {
                if (value.window.kind === "rolling")
                  onChange({
                    ...value,
                    window: {
                      ...value.window,
                      end_offset_seconds: Number(event.target.value),
                    },
                  });
              }}
            />
          </Field>
          <p className="muted">
            窗口为 [评估时间 − 偏移 − 长度, 评估时间 −
            偏移)。偏移不会改变知识可用截止。
          </p>
        </>
      )}
      {value.freshness.kind === "bounded" && (
        <Field label={`${name} 水位最大年龄（秒）`}>
          <Input
            type="number"
            min={0}
            max={FeatureFormLimits.maxSeconds}
            disabled={disabled}
            value={value.freshness.max_age_seconds}
            onChange={(event) =>
              onChange({
                ...value,
                freshness: {
                  ...value.freshness,
                  kind: "bounded",
                  max_age_seconds: Number(event.target.value),
                },
              })
            }
          />
        </Field>
      )}
      {temporal.kind === "source" ? (
        <>
          {[
            ["event_time_path", "业务事件/指标生效时间路径"],
            ["available_at_path", "来源可用时间路径"],
            ["watermark_path", "完整摄入水位路径"],
            ...(value.window.kind === "rolling"
              ? [
                  ["window_start_path", "响应窗口起点路径"],
                  ["window_end_path", "响应窗口终点路径"],
                ]
              : []),
          ].map(([key, label]) => (
            <Field key={key} label={`${name} ${label}`}>
              <Input
                disabled={disabled}
                value={typeof temporal[key] === "string" ? temporal[key] : ""}
                onChange={(event) =>
                  onChange({
                    ...value,
                    temporal: { ...temporal, [key]: event.target.value },
                  })
                }
              />
            </Field>
          ))}
          <p className="muted">
            路径读取原始响应；时间须带时区。可用时间晚于评估时间、未知水位或不完整窗口均不会进入规则。
          </p>
        </>
      ) : (
        <p className="muted">
          {temporal.kind === "constant"
            ? "无输入常量：时间与新鲜度不适用。"
            : `派生来源：${temporal.from_bindings.join("、")}。按全部输入保守继承，不能改变输入统计窗口。`}
        </p>
      )}
    </>
  );
}
