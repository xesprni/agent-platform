/** 组件检查使用只读接口。只有显式初始化调用会修改当前应用库的 SDK 结构。 */
import { z } from "zod";
import { ApiRequestLimits, api } from "../../api/client";
import type { components } from "../../api/generated/openapi";

const componentSchema = z.object({
  key: z.enum([
    "api",
    "database",
    "broker",
    "worker",
    "beat",
    "kafka_ingress",
    "result_delivery",
    "agent_persistence",
  ]),
  state: z.enum([
    "ready",
    "standby",
    "starting",
    "unavailable",
    "unobserved",
    "needs_initialization",
    "inconsistent",
  ]),
  detail: z.string(),
  missing_tables: z.array(z.string()),
  can_initialize: z.boolean(),
  latency_ms: z.number().int().nonnegative().nullish(),
}) satisfies z.ZodType<components["schemas"]["SystemComponentStatus"]>;

const queueSchema = z.object({
  name: z.enum(["rule", "agent", "control"]),
  pending: z.number().int().nonnegative().nullable(),
});

const count = z.number().int().nonnegative();
const roleObservation = z.object({
  phase: z.enum([
    "starting",
    "active",
    "standby",
    "unavailable",
    "stopped",
    "missing",
    "stale",
  ]),
  heartbeat_age_seconds: count.nullish(),
  worker: z
    .object({ active_tasks: count, pool_slots: count.nullish() })
    .nullish(),
  beat: z
    .object({
      tick_interval_seconds: z.number().positive(),
      lease_seconds: z.number().positive(),
      last_published_at: z.iso.datetime({ offset: true }).nullish(),
    })
    .nullish(),
}) satisfies z.ZodType<components["schemas"]["RoleObservation"]>;

const metricsSchema = z.object({
  api: z.object({
    uptime_seconds: count,
    completed_requests: count,
    server_errors: count,
    mean_duration_ms: count.nullable(),
  }),
  worker: roleObservation.nullable(),
  beat: roleObservation.nullable(),
  kafka_ingress: roleObservation.nullish(),
  result_delivery: roleObservation.nullish(),
  database: z.object({
    checked_out: count.nullish(),
    idle: count.nullish(),
    capacity: count.nullish(),
  }),
  broker: z.object({
    used_memory_bytes: count.nullish(),
    connected_clients: count.nullish(),
  }),
  agent_persistence: z.object({
    present_tables: count.nullish(),
    required_tables: count,
    checkpoint_readable: z.boolean().nullish(),
    store_readable: z.boolean().nullish(),
  }),
}) satisfies z.ZodType<components["schemas"]["ComponentMetrics"]>;

const reportSchema = z.object({
  checked_at: z.iso.datetime({ offset: true }),
  components: z.array(componentSchema),
  // 滚动发布时，旧 API 返回的快照仍用于展示组件，队列读数暂缺。
  queues: z.array(queueSchema).default([]),
  metrics: metricsSchema.nullish(),
}) satisfies z.ZodType<components["schemas"]["ComponentStatusReport"]>;

export type SystemComponent = z.infer<typeof componentSchema>;
export type QueueDepth = z.infer<typeof queueSchema>;
export type ComponentMetrics = z.infer<typeof metricsSchema>;

export function readComponentStatus(signal: AbortSignal) {
  return api.request(
    "/system/components?include_async_roles=true",
    reportSchema,
    { signal },
  );
}

/** 回执绑定 Agent 对话存储；代理超时或回执不完整时，调用方再次读取状态。 */
export function initializeAgentPersistence() {
  return api.request(
    "/system/components/agent-persistence/initialize",
    componentSchema.refine(
      (component) => component.key === "agent_persistence",
    ),
    { method: "POST", timeoutMs: ApiRequestLimits.componentInitializationMs },
  );
}
