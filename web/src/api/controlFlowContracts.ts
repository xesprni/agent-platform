/** 分支编辑的运行时结构校验；预算与节点种类从后端导出，执行合法性仍由 Compiler 判断。 */
import { z } from "zod";
import { controlFlowDefaults } from "./generated/controlFlowDefaults";

const identifier = z.string().regex(new RegExp(controlFlowDefaults.idPattern));
const label = z.string().max(controlFlowDefaults.maxLabelLength);
export const branchConfigSchema = z
  .object({
    cases: z
      .array(
        z
          .object({
            id: identifier,
            label,
            condition: z.string().max(controlFlowDefaults.maxConditionLength),
          })
          .passthrough(),
      )
      .max(controlFlowDefaults.maxCases),
    default_case: z.object({ id: identifier, label }).passthrough(),
  })
  .passthrough();
export const mergeConfigSchema = z
  .object({
    branch_ref: z.string(),
    cases: z
      .array(
        z
          .object({
            case_id: identifier,
            bindings: z.record(z.string(), z.string()),
          })
          .passthrough(),
      )
      .max(controlFlowDefaults.maxCases + 1),
  })
  .passthrough();

export type BranchConfig = z.infer<typeof branchConfigSchema>;
export type MergeConfig = z.infer<typeof mergeConfigSchema>;
