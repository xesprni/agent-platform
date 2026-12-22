/** 表单草稿只组织本次绑定，不承载来源凭据或运行身份。 */
import type { KafkaTrigger, TriggerDraft } from "./types";
import { kafkaTriggerConstraints } from "../../api/generated/kafkaTriggerConstraints";

class TriggerFormRules {
  static readonly topicPattern = new RegExp(
    kafkaTriggerConstraints.topicPattern,
  );
  static readonly reservedTopics = new Set([".", ".."]);
}
export function initialTriggerDraft(editing?: KafkaTrigger): TriggerDraft {
  return {
    name: editing?.name ?? "",
    connectionId: editing?.connection_id ?? "",
    connectionName: editing?.connection_name ?? "",
    connectionRevision: editing?.connection_revision ?? 1,
    topic: editing?.topic ?? "",
    policyId: editing?.policy_id ?? "",
    policyName: editing?.policy_name ?? "",
    initialPosition: "",
    enabled: editing?.enabled ?? false,
    messageSchema: editing?.message_schema ?? null,
    routingRule: editing?.routing_rule ?? null,
  };
}
export function triggerDraftErrors(
  draft: TriggerDraft,
  needsInitialPosition: boolean,
  sourceMode: "registered" | "direct" = "registered",
): Partial<Record<keyof TriggerDraft, string>> {
  const errors: Partial<Record<keyof TriggerDraft, string>> = {};
  if (
    !draft.name.trim() ||
    Array.from(draft.name.trim()).length > kafkaTriggerConstraints.nameMaxLength
  )
    errors.name = `请输入 1–${kafkaTriggerConstraints.nameMaxLength} 个字符的触发器名称。`;
  if (sourceMode === "registered" && !draft.connectionId)
    errors.connectionId = "请选择 Kafka 数据源。";
  if (
    sourceMode === "registered" &&
    (!Number.isInteger(draft.connectionRevision) ||
      draft.connectionRevision < 1)
  )
    errors.connectionRevision = "连接修订必须为正整数。";
  if (
    !TriggerFormRules.topicPattern.test(draft.topic.trim()) ||
    draft.topic.trim().length > kafkaTriggerConstraints.topicMaxLength ||
    TriggerFormRules.reservedTopics.has(draft.topic.trim())
  )
    errors.topic = `Topic 需为 1–${kafkaTriggerConstraints.topicMaxLength} 个字母、数字、点、下划线或短横线，不能仅为点。`;
  if (!draft.policyId)
    errors.policyId = "请选择策略；启用触发器前需完成策略发布。";
  if (needsInitialPosition && !draft.initialPosition)
    errors.initialPosition = "首次订阅必须明确选择消费起点。";
  return errors;
}

/** MySQL JSON 可能重排对象键；结果未知核验按内容比较，不能误认未提交。 */
export function sameMessageSchema(left: unknown, right: unknown): boolean {
  const stable = (value: unknown): string =>
    JSON.stringify(value ?? null, (_key, child: unknown) => {
      if (
        child !== null &&
        typeof child === "object" &&
        !Array.isArray(child)
      ) {
        return Object.fromEntries(
          Object.entries(child).sort(([leftKey], [rightKey]) =>
            leftKey.localeCompare(rightKey),
          ),
        );
      }
      return child;
    });
  return stable(left) === stable(right);
}
