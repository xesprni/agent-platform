import { kafkaInputEvidenceSchema } from "../../api/kafkaInputContracts";
/** 消息边界按持久事实解析；未知状态原样保留，原文仅独立请求。 */
import { z } from "zod";
import { formatUtcDateTime } from "../../components/date-time/localDateTime";

export const messageSchema = z.object({
  id: z.string(),
  source_id: z.string(),
  topic: z.string(),
  partition: z.number().int(),
  offset: z.number().int(),
  payload_digest: z.string(),
  status: z.string(),
  run_id: z.string().nullable(),
  error_code: z.string().nullable(),
  created_at: z.string(),
  policy_id: z.string().nullable(),
  policy_name: z.string().nullable(),
  scenario: z.string().nullable(),
  payload_size: z.number().nullable(),
  metadata_size: z.number().nullable(),
  storage_status: z.string(),
  broker_timestamp: z.number().nullable(),
  submit_attempts: z.number(),
  next_attempt_at: z.string().nullable(),
  updated_at: z.string().nullable(),
  routing_mode: z.enum(["LEGACY", "TRIGGER"]).default("LEGACY"),
  subscription_id: z.string().nullable().default(null),
  route_count: z.number().int().default(0),
  accepted_routes: z.number().int().default(0),
  rejected_routes: z.number().int().default(0),
  pending_routes: z.number().int().default(0),
});
export type KafkaMessage = z.infer<typeof messageSchema>;
export const messagePayloadSchema = z.object({
  message_id: z.string(),
  storage_status: z.string(),
  value_base64: z.string().nullable(),
  value_text: z.string().nullable(),
  key_base64: z.string().nullable(),
  headers: z.array(
    z.object({ key: z.string(), value_base64: z.string().nullable() }),
  ),
  payload_size: z.number().nullable(),
  metadata_size: z.number().nullable(),
});
export const messageOperationSchema = z.object({
  id: z.string(),
  message_id: z.string(),
  action: z.string(),
  status: z.string(),
  run_id: z.string().nullable(),
  source_run_id: z.string().nullable(),
  actor_id: z.string(),
  version_mode: z.string().nullable(),
  error_code: z.string().nullable(),
  created_at: z.string(),
  route_id: z.string().nullable().default(null),
});
export type MessageOperation = z.infer<typeof messageOperationSchema>;
export const messageRouteSchema = z.object({
  id: z.string(),
  message_id: z.string(),
  trigger_id: z.string(),
  trigger_name: z.string(),
  trigger_revision: z.number().int(),
  policy_id: z.string(),
  policy_name: z.string(),
  scenario: z.string(),
  status: z.string(),
  run_id: z.string().nullable(),
  error_code: z.string().nullable(),
  submit_attempts: z.number().int(),
  next_attempt_at: z.string().nullable(),
  actor_id: z.string(),
  created_at: z.string(),
  updated_at: z.string(),
  policy_version: z.number().int().nullable().optional(),
  run_status: z.string().nullable().optional(),
});
export type MessageRoute = z.infer<typeof messageRouteSchema>;
export const messageAttemptSchema = z.object({
  input_evidence: kafkaInputEvidenceSchema.nullable().optional(),
  id: z.string(),
  attempt: z.number(),
  status: z.string(),
  error_code: z.string().nullable(),
  actor_id: z.string(),
  created_at: z.string(),
});

export class MessagePresentation {
  static readonly recoverableExhaustion = "MESSAGE_SUBMIT_EXHAUSTED";
  static readonly operationStatuses: Readonly<Record<string, string>> = {
    ACCEPTED: "已接受",
    FAILED: "失败",
  };
  static readonly statuses: Readonly<Record<string, string>> = {
    IGNORED: "未命中路由（已忽略）",
    RECEIVED: "已接收",
    SUBMIT_RETRY_WAIT: "等待重新提交",
    ACCEPTED: "已接受",
    REJECTED: "已拒绝",
    PARTIAL: "部分已接受",
  };
  static readonly storage: Readonly<Record<string, string>> = {
    AVAILABLE: "完整原文已保存",
    TOO_LARGE: "原文超限未保存",
    UNAVAILABLE: "历史原文不可用",
  };
  static readonly actions: Readonly<Record<string, string>> = {
    INITIAL: "首次提交",
    RETRY: "重试提交",
    REPROCESS: "重新处理",
    REPLAY: "快照回放",
  };
}

/** 自动预算耗尽允许人工提交，非法原文等永久拒绝不提供恢复按钮。 */
export function canRetryMessage(
  message: Pick<KafkaMessage, "storage_status" | "status" | "error_code">,
): boolean {
  return (
    message.storage_status === "AVAILABLE" &&
    (["RECEIVED", "SUBMIT_RETRY_WAIT"].includes(message.status) ||
      (message.status === "REJECTED" &&
        message.error_code === MessagePresentation.recoverableExhaustion))
  );
}

export const messageStatisticsSchema = z.object({
  total_messages: z.number(),
  stored_bytes: z.number(),
  pending_messages: z.number(),
  rejected_messages: z.number(),
  unavailable_payloads: z.number(),
  oldest_pending_at: z.string().nullable(),
  total_routes: z.number().int().default(0),
  pending_routes: z.number().int().default(0),
  rejected_routes: z.number().int().default(0),
});

/** 展示服务器时刻并保留时区；无效历史值不伪造时间。 */
export function messageTime(value: string | null): string {
  return formatUtcDateTime(value);
}
