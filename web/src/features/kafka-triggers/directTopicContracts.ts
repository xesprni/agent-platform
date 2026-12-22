/** Topic 自包含 Kafka 配置；公开响应不包含用户名、密码或密文。 */
import { z } from "zod";
import type { components } from "../../api/generated/openapi";
import { kafkaTriggerSchema } from "./types";

export const topicSourceSchema = z.object({
  subscription_id: z.string(),
  subscription_revision: z.number().int(),
  connection_id: z.string(),
  connection_revision: z.number().int(),
  bootstrap_servers: z.array(z.string()),
  security_protocol: z.enum(["PLAINTEXT", "SSL", "SASL_PLAINTEXT", "SASL_SSL"]),
  sasl_mechanism: z.enum(["PLAIN", "SCRAM-SHA-256", "SCRAM-SHA-512"]),
  topic: z.string(),
  consumer_group: z.string(),
  initial_position: z.enum(["LATEST", "EARLIEST"]),
  authentication_configured: z.boolean(),
  enabled_routes: z.number().int(),
  has_consumed: z.boolean(),
});
export const directTopicResultSchema = z.object({
  source: topicSourceSchema,
  routes: z.array(kafkaTriggerSchema),
});
export type TopicSource = z.infer<typeof topicSourceSchema>;
export type DirectTopicResult = z.infer<typeof directTopicResultSchema>;
export type CreateDirectTopic =
  components["schemas"]["CreateDirectTopicCommand"];
export type UpdateDirectTopic =
  components["schemas"]["UpdateDirectTopicCommand"];
export type KafkaConnectionInput =
  components["schemas"]["KafkaConnectionInput"];
export interface KafkaConnectionDraft {
  brokers: string;
  securityProtocol: TopicSource["security_protocol"];
  saslMechanism: TopicSource["sasl_mechanism"];
  consumerGroup: string;
  username: string;
  password: string;
  replaceCredential: boolean;
}
export function initialKafkaConnection(
  source?: TopicSource,
): KafkaConnectionDraft {
  return {
    brokers: source?.bootstrap_servers.join("\n") ?? "",
    securityProtocol: source?.security_protocol ?? "PLAINTEXT",
    saslMechanism: source?.sasl_mechanism ?? "PLAIN",
    consumerGroup: source?.consumer_group ?? "",
    username: "",
    password: "",
    replaceCredential: false,
  };
}
export function kafkaConnectionInput(
  draft: KafkaConnectionDraft,
  source?: TopicSource,
): KafkaConnectionInput {
  return {
    bootstrap_servers: draft.brokers
      .split(/[,\n]+/)
      .map((item) => item.trim())
      .filter(Boolean),
    security_protocol: draft.securityProtocol,
    sasl_mechanism: draft.saslMechanism,
    ...(draft.securityProtocol.startsWith("SASL") &&
    (!source?.authentication_configured ||
      !source.security_protocol.startsWith("SASL") ||
      draft.replaceCredential)
      ? {
          credential: {
            username: draft.username,
            password: draft.password,
            headers: {},
          },
        }
      : {}),
  };
}
export function kafkaConnectionErrors(
  draft: KafkaConnectionDraft,
  source?: TopicSource,
): Record<string, string> {
  const errors: Record<string, string> = {};
  const addresses = draft.brokers
    .split(/[,\n]+/)
    .map((item) => item.trim())
    .filter(Boolean);
  if (
    !addresses.length ||
    addresses.length > 20 ||
    addresses.some(
      (address) =>
        !/^(\[[^\]\s]+\]|[^\s:/@?#%]+):\d+$/.test(address) ||
        Number(address.slice(address.lastIndexOf(":") + 1)) < 1 ||
        Number(address.slice(address.lastIndexOf(":") + 1)) > 65535,
    )
  )
    errors.brokers =
      "请输入 1–20 个有效的 host:port，多个地址用逗号或换行分隔。";
  if (
    !/^[a-zA-Z0-9._-]{1,200}$/.test(draft.consumerGroup) ||
    [".", ".."].includes(draft.consumerGroup)
  )
    errors.consumerGroup =
      "请输入有效消费组名称（字母、数字、点、下划线或短横线）。";
  if (
    draft.securityProtocol.startsWith("SASL") &&
    (!source?.authentication_configured ||
      !source.security_protocol.startsWith("SASL") ||
      draft.replaceCredential)
  ) {
    if (!draft.username) errors.username = "请输入 SASL 用户名。";
    if (!draft.password) errors.password = "请输入 SASL 密码。";
  }
  return errors;
}
