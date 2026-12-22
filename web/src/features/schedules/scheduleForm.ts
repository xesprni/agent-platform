/** 计划表单提交边界：只移除不属于所选目标的已知字段，未知字段由严格 schema 拒绝。 */
import type { JsonObject } from "../../api/contracts";
import { scheduleParametersSchema, type Schedule } from "./types";
import { businessIdSchema } from "../../api/businessIdentity";

interface ScheduleParameterOptions {
  target: Schedule["target_kind"];
  versionMode: Schedule["version_mode"];
  parameters: JsonObject;
}

export function prepareScheduleParameters({
  target,
  versionMode,
  parameters,
}: ScheduleParameterOptions) {
  const next = { ...parameters };
  if (target !== "RULE_EVALUATION" && target !== "REPLAY")
    delete next.business_id;
  if (target !== "DATA_SCAN") delete next.scan;
  if (target !== "AGENT_ANALYSIS") {
    delete next.profile_id;
    delete next.profile_revision;
    delete next.content;
  }
  if (target !== "REPLAY") {
    delete next.source_run_id;
    delete next.candidate_change_id;
  } else {
    delete next.policy_id;
    delete next.policy_version;
  }
  if (target === "AGENT_ANALYSIS") delete next.policy_version;
  if (versionMode === "active") {
    delete next.policy_version;
    delete next.profile_revision;
  }
  const result = scheduleParametersSchema.parse(next);
  if (target === "RULE_EVALUATION") businessIdSchema.parse(result.business_id);
  if (
    (target === "RULE_EVALUATION" || target === "DATA_SCAN") &&
    !result.policy_id
  )
    throw new Error("请选择目标策略。");
  if (
    (target === "RULE_EVALUATION" || target === "DATA_SCAN") &&
    versionMode === "fixed" &&
    !result.policy_version
  )
    throw new Error("请填写固定策略版本。");
  if (
    target === "AGENT_ANALYSIS" &&
    (!result.profile_id ||
      (versionMode === "fixed" && !result.profile_revision))
  )
    throw new Error("请选择分析 Agent，并在固定版本模式填写已发布修订。");
  if (target === "REPLAY" && !result.source_run_id)
    throw new Error("请填写原运行编号。");
  if (target === "DATA_SCAN") {
    const scan = result.scan;
    if (!scan) throw new Error("请配置扫描连接、操作与初始游标。");
    scan.source_consistency ??= "watermark";
    if (
      scan.source_consistency === "watermark" &&
      !scan.operation.quality?.watermark_path?.trim()
    )
      throw new Error(
        "可迟到数据必须配置完整摄入水位路径；只有严格追加来源可选择 append_only。",
      );
    if (!scan.operation.query?.trim() && !scan.operation.path?.trim())
      throw new Error("请填写参数化扫描 SQL 或 HTTP 路径。");
  }
  return result;
}
