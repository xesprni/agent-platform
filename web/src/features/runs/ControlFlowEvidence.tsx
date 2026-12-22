/** 控制证据与数据质量分别展示；未认识的原因原样保留，不猜测路径是否执行。 */
import { z } from "zod";
import { controlFlowDefaults } from "../../api/generated/controlFlowDefaults";
import { MetadataList } from "../../components/ui";
const controlSchema = z.object({
  branch_id: z.string(),
  selected_case: z.string().optional(),
  reason: z.string().optional(),
});
const reasonLabels: Record<string, string> = {
  [controlFlowDefaults.reasons.NOT_SELECTED]: "未选中此路径，未执行",
  [controlFlowDefaults.reasons.UNAVAILABLE]: "条件分支不可用，路径未执行",
};
export function ControlFlowEvidence({ value }: { value: unknown }) {
  const parsed = controlSchema.safeParse(value);
  if (!parsed.success) return null;
  const control = parsed.data;
  return (
    <MetadataList
      items={[
        { label: "条件分支", value: control.branch_id },
        ...(control.selected_case
          ? [{ label: "所选出口", value: control.selected_case }]
          : []),
        ...(control.reason
          ? [
              {
                label: "路径状态",
                value: reasonLabels[control.reason] ?? control.reason,
              },
            ]
          : []),
      ]}
    />
  );
}
