/** 逐字段证据只读展示；来源包与当前候选可能不同，不能重标采集身份。 */
import { z } from "zod";
import {
  Disclosure,
  JsonDetails,
  MetadataList,
  Status,
} from "../../components/ui";
import "./feature-evidence.css";
const evidenceSchema = z.record(
  z.string(), z
    .object({
      definition_ref: z.object({
        owner_kind: z.string(),
        owner_ref: z.string(),
        feature_name: z.string(),
        bundle_digest: z.string(),
        contract_digest: z.string(),
      }),
      value_schema_digest: z.string(),
      unit: z.string(),
      temporal_kind: z
        .enum(["source", "derived", "constant"])
        .nullable()
        .optional(),
      status: z.string(),
      consumable: z.boolean(),
      degraded: z.boolean().optional(),
      reason_code: z.string().nullable().optional(),
      as_of_time: z.string(),
      captured_at: z.string(),
      event_time: z.string().nullable(),
      available_at: z.string().nullable(),
      source_watermark: z.string().nullable(),
      window_start: z.string().nullable(),
      window_end: z.string().nullable(),
      computed_at: z.string().nullable().optional(),
      expected_window_start: z.string().nullable().optional(),
      expected_window_end: z.string().nullable().optional(),
    })
    .passthrough(),
);
interface FeatureEvidenceProps {
  value: unknown;
  hasSourceSnapshot?: boolean;
}
class FeatureTimeLabels {
  static readonly kinds = {
    source: "外部来源",
    derived: "派生计算",
    constant: "无输入常量",
  };
}
export function FeatureEvidence({
  value,
  hasSourceSnapshot = false,
}: FeatureEvidenceProps) {
  if (
    value === undefined ||
    (value && typeof value === "object" && Object.keys(value).length === 0)
  )
    return hasSourceSnapshot ? (
      <p className="muted">
        此历史数据快照未保存逐字段时间与单位证据，不能据此判断特征质量。
      </p>
    ) : null;
  const parsed = evidenceSchema.safeParse(value);
  if (!parsed.success)
    return <JsonDetails title="特征证据（结构未识别）" value={value} />;
  return (
    <div className="policy-editor-section feature-evidence">
      <Disclosure
        title={`逐字段特征证据 · ${Object.keys(parsed.data).length} 项`}
      >
        {Object.entries(parsed.data).map(([name, field]) => {
          const missingTime =
            field.temporal_kind === "constant"
              ? "不适用（常量）"
              : "未知：未保存时间证据";
          return (
            <section key={name} aria-label={`特征证据 ${name}`}>
              <div className="toolbar">
                <h4>
                  {name} · {field.unit}
                </h4>
                <Status value={field.status} />
                <span>
                  {field.consumable ? "允许消费" : "不可消费"}
                  {field.degraded ? " · 保留降级事实" : ""}
                </span>
              </div>
              <MetadataList
                items={[
                  {
                    label: "业务事件 / 指标生效时间",
                    value: field.event_time ?? missingTime,
                  },
                  {
                    label: "来源可用时间",
                    value: field.available_at ?? missingTime,
                  },
                  {
                    label: "完整摄入水位",
                    value: field.source_watermark ?? missingTime,
                  },
                  {
                    label: "时间证据类型",
                    value: field.temporal_kind
                      ? FeatureTimeLabels.kinds[field.temporal_kind]
                      : "未知：旧证据未声明",
                  },
                  { label: "固定评估时间", value: field.as_of_time },
                  {
                    label:
                      field.definition_ref.owner_kind === "operation"
                        ? "实际采集时间"
                        : "证据记录时间",
                    value: field.captured_at,
                  },
                  ...(field.computed_at
                    ? [{ label: "实际计算时间", value: field.computed_at }]
                    : []),
                  {
                    label: "实际统计窗口",
                    value:
                      field.window_start && field.window_end
                        ? `[${field.window_start}, ${field.window_end})`
                        : field.temporal_kind === "constant"
                          ? "不适用（常量）"
                          : "无统计窗口或缺少边界证据",
                  },
                  ...(field.expected_window_start && field.expected_window_end
                    ? [
                        {
                          label: "声明预期窗口",
                          value: `[${field.expected_window_start}, ${field.expected_window_end})`,
                        },
                      ]
                    : []),
                  { label: "质量原因", value: field.reason_code ?? "无错误" },
                  {
                    label: "来源定义",
                    value: `${field.definition_ref.owner_kind}:${field.definition_ref.owner_ref}/${field.definition_ref.feature_name}`,
                  },
                ]}
              />
              <p className="muted">
                来源包摘要属于采集或计算当时的固定版本；候选回放不会将原采集证据改写成新版本。
              </p>
              <JsonDetails
                title={`${name} 固定 schema 与完整来源证据`}
                value={field}
              />
            </section>
          );
        })}
      </Disclosure>
    </div>
  );
}
