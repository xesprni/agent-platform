/** LLM 证据只读展示固定模型、完整调用链与复用状态；未知 usage 不显示为零。 */
import { useState } from "react";
import { z } from "zod";
import {
  Disclosure,
  Field,
  JsonDetails,
  MetadataList,
  Select,
} from "../../components/ui";
const evidenceSchema = z.object({
  model_id: z.string(),
  model_connection_id: z.string(),
  model_revision: z.number().int(),
  output_mode: z.string(),
  skills: z.array(
    z.object({
      asset_id: z.string(),
      revision: z.number().int(),
      digest: z.string(),
    }),
  ),
  model_calls: z.number().int().nonnegative(),
  tool_calls: z.number().int().nonnegative(),
  total_tokens: z.number().nullable(),
  reused: z.boolean(),
  steps: z.array(
    z.object({
      kind: z.string(),
      index: z.number().int(),
      name: z.string(),
      status: z.string(),
      elapsed_ms: z.number().nullable(),
      evidence_key: z.string(),
      input: z.unknown(),
      output: z.unknown(),
      error_code: z.string().nullable(),
    }),
  ),
});
const statusLabels: Record<string, string> = {
  completed: "已完成",
  rejected: "已拒绝",
  unknown: "结果未知",
  failed: "失败",
};
const kindLabels: Record<string, string> = {
  model: "模型",
  tool: "工具",
  skill: "Skill",
};
export function LlmEvidence({ value }: { value: unknown }) {
  const [selected, setSelected] = useState(0);
  if (value === undefined || value === null) return null;
  const parsed = evidenceSchema.safeParse(value);
  if (!parsed.success)
    return <JsonDetails title="LLM 原始证据（结构未识别）" value={value} />;
  const evidence = parsed.data;
  const step =
    evidence.steps[Math.min(selected, Math.max(0, evidence.steps.length - 1))];
  return (
    <section aria-label="LLM 节点证据">
      <h4>LLM 调用</h4>
      <MetadataList
        items={[
          { label: "模型", value: evidence.model_id },
          {
            label: "连接修订",
            value: `${evidence.model_connection_id} · r${evidence.model_revision}`,
          },
          {
            label: "输出模式",
            value:
              evidence.output_mode === "text"
                ? "文本"
                : evidence.output_mode === "json_schema"
                  ? "JSON Schema"
                  : evidence.output_mode,
          },
          {
            label: "证据来源",
            value: evidence.reused
              ? "复用历史快照（未调用外部服务）"
              : "本次执行",
          },
          {
            label: "模型 / 工具调用",
            value: `${evidence.model_calls} / ${evidence.tool_calls}`,
          },
          {
            label: "Token 用量",
            value:
              evidence.total_tokens === null
                ? "未知（模型未提供完整 usage）"
                : String(evidence.total_tokens),
          },
        ]}
      />
      {evidence.skills.length > 0 && (
        <Disclosure title={`固定 Skill · ${evidence.skills.length} 项`}>
          <MetadataList
            items={evidence.skills.map((skill) => ({
              label: `${skill.asset_id} · r${skill.revision}`,
              value: skill.digest,
            }))}
          />
        </Disclosure>
      )}
      {evidence.steps.length > 0 && (
        <>
          <Field label="选择 LLM 调用步骤">
            <Select
              value={String(Math.min(selected, evidence.steps.length - 1))}
              onChange={(event) => setSelected(Number(event.target.value))}
            >
              {evidence.steps.map((entry, index) => (
                <option key={`${entry.evidence_key}:${index}`} value={index}>
                  {entry.index + 1}. {kindLabels[entry.kind] ?? entry.kind} ·{" "}
                  {entry.name} · {statusLabels[entry.status] ?? entry.status}
                </option>
              ))}
            </Select>
          </Field>
          {step && (
            <section aria-label="LLM 调用步骤">
              <MetadataList
                items={[
                  {
                    label: "状态",
                    value: statusLabels[step.status] ?? step.status,
                  },
                  {
                    label: "耗时",
                    value:
                      step.elapsed_ms === null
                        ? "未知"
                        : `${step.elapsed_ms} ms`,
                  },
                  { label: "证据标识", value: step.evidence_key },
                  ...(step.error_code
                    ? [{ label: "错误码", value: step.error_code }]
                    : []),
                ]}
              />
              {step.status === "unknown" && (
                <p role="status">外部调用结果未知；没有按失败自动重发。</p>
              )}
              <JsonDetails title="步骤输入 / 参数" value={step.input} />
              <JsonDetails title="步骤输出 / 回执" value={step.output} />
            </section>
          )}
        </>
      )}
      <JsonDetails title="完整 LLM 调用证据" value={value} />
    </section>
  );
}
