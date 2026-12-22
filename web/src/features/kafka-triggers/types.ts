/** 触发器公开边界只包含来源、目标与修订，凭据始终留在连接模块。 */
import { z } from "zod";
import { routingRuleSchema, type RoutingRule } from "./routingContracts";
import { jsonObject, type JsonObject } from "../../api/contracts";
import type { components } from "../../api/generated/openapi";
import { kafkaTriggerConstraints } from "../../api/generated/kafkaTriggerConstraints";

export const initialPositionSchema = z.enum(
  kafkaTriggerConstraints.initialPositions,
);
export const kafkaTriggerSchema = z.object({
  id: z.string(),
  name: z.string(),
  subscription_id: z.string(),
  connection_id: z.string(),
  connection_name: z.string(),
  connection_revision: z.number().int(),
  topic: z.string(),
  policy_id: z.string(),
  policy_name: z.string(),
  scenario: z.string(),
  message_schema: jsonObject.nullable().optional(),
  routing_rule: routingRuleSchema.nullable().optional(),
  enabled: z.boolean(),
  revision: z.number().int(),
  service_identity_id: z.string(),
  initial_position: initialPositionSchema,
  consumed_messages: z.number().int().nonnegative().optional(),
  runtime_status: z.enum(["STOPPED", "RUNNING", "ERROR", "UNKNOWN"]).optional(),
  created_at: z.string(),
});
export const kafkaSubscriptionSchema = z.object({
  id: z.string(),
  connection_id: z.string(),
  connection_name: z.string(),
  connection_revision: z.number().int(),
  topic: z.string(),
  source_id: z.string(),
  consumer_group: z.string(),
  initial_position: initialPositionSchema,
  revision: z.number().int(),
  initialized_partitions: z.number().int(),
  enabled_triggers: z.number().int(),
  created_at: z.string(),
});
export const triggerRevisionSchema = z.object({
  trigger_id: z.string(),
  revision: z.number().int(),
  definition: z.record(z.string(), z.unknown()),
  content_digest: z.string(),
  created_at: z.string(),
});
export type KafkaTrigger = z.infer<typeof kafkaTriggerSchema>;
export type KafkaSubscription = z.infer<typeof kafkaSubscriptionSchema>;
export type InitialPosition = components["schemas"]["InitialPosition"];
export type CreateKafkaTriggerRequest =
  components["schemas"]["CreateKafkaTriggerCommand"];
export type UpdateKafkaTriggerRequest =
  components["schemas"]["UpdateKafkaTriggerCommand"];
export type SetKafkaTriggerEnabledRequest =
  components["schemas"]["SetKafkaTriggerEnabledCommand"];
export type UpdateKafkaSubscriptionRequest =
  components["schemas"]["UpdateKafkaSubscriptionCommand"];

export interface TriggerDraft {
  name: string;
  connectionId: string;
  connectionName: string;
  connectionRevision: number;
  topic: string;
  policyId: string;
  policyName: string;
  initialPosition: InitialPosition | "";
  enabled: boolean;
  messageSchema: JsonObject | null;
  routingRule: RoutingRule | null;
}
export class TriggerPresentation {
  static readonly initialPositions: Readonly<Record<InitialPosition, string>> =
    {
      LATEST: "首次消费启动时的最新位置",
      EARLIEST: "最早保留位置（包含历史消息）",
    };
}
