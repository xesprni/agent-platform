/** 投递与计算状态分离，UNKNOWN 不映射成失败或回滚。 */
import { z } from "zod";
import { formatUtcDateTime } from "../../components/date-time/localDateTime";
export const deliverySchema = z.object({
  id: z.string(),
  run_id: z.string(),
  policy_id: z.string().nullable(),
  policy_version: z.number().nullable(),
  policy_name: z.string().nullable().optional(),
  message_preview: z.string().nullable().optional(),
  send_time: z.string().nullable().optional(),
  output_id: z.string(),
  kind: z.string(),
  event_id: z.string(),
  status: z.string(),
  attempt: z.number(),
  max_attempts: z.number(),
  error_code: z.string().nullable(),
  next_attempt_at: z.string().nullable(),
  expires_at: z.string().nullable(),
  created_at: z.string(),
  sent_at: z.string().nullable(),
});
export type Delivery = z.infer<typeof deliverySchema>;
export const deliveryDetailSchema = deliverySchema.extend({
  payload: z.record(z.string(), z.unknown()),
  target: z.record(z.string(), z.unknown()),
  redis_command: z.record(z.string(), z.unknown()).nullable(),
  payload_digest: z.string(),
});
export const deliveryAttemptSchema = z.object({
  id: z.string(),
  attempt: z.number(),
  status: z.string(),
  started_at: z.string(),
  ended_at: z.string().nullable(),
  error_code: z.string().nullable(),
  receipt: z.record(z.string(), z.unknown()).nullable(),
});
export class DeliveryPresentation {
  static readonly maxMessageSearchChars = 256;
  static readonly refreshIntervalMs = 2000;
  static readonly refreshAttempts = 10;
  static readonly statuses: Readonly<Record<string, string>> = {
    PENDING: "等待投递",
    SENDING: "投递中",
    RETRY_WAIT: "等待重试",
    SENT: "已确认送达",
    FAILED: "投递失败",
    UNKNOWN: "结果未知",
    EXPIRED: "已过期",
  };
  static readonly kinds: Readonly<Record<string, string>> = {
    kafka: "Kafka Producer",
    http: "Http API Callback",
    websocket: "WebSocket Push",
    redis: "Redis",
    mysql: "MySQL",
  };
  static readonly immutable = new Set([
    "SENT",
    "EXPIRED",
    "SENDING",
    "PENDING",
    "RETRY_WAIT",
  ]);

  /** 时间字段可能保留已完成尝试的排期；只有待执行状态才将其解释为下一次计划。 */
  static nextAttempt(delivery: Delivery): string {
    if (delivery.status === "PENDING" || delivery.status === "RETRY_WAIT")
      return delivery.next_attempt_at
        ? formatUtcDateTime(delivery.next_attempt_at)
        : "未安排";
    if (["SENT", "FAILED", "EXPIRED"].includes(delivery.status))
      return "不再自动重试";
    if (delivery.status === "SENDING") return "本次尝试执行中";
    if (delivery.status === "UNKNOWN")
      return "未确认；自动恢复取决于幂等能力及剩余预算";
    return "未安排";
  }
}
