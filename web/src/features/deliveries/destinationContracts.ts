/** 独立投递目标公开信息，不接收凭据回显。 */
import { z } from "zod";
export const destinationKind = z.enum(["kafka", "http", "websocket"]);
export type DestinationKind = z.infer<typeof destinationKind>;
export const destinationSchema = z.object({
  id: z.string(),
  name: z.string(),
  description: z.string(),
  kind: destinationKind,
  enabled: z.boolean(),
  revision: z.number().int(),
  active_version: z.number().int(),
  configuration: z.object({
    kind: destinationKind,
    operation_id: z.string().optional(),
    url: z.string().nullable().optional(),
    topic: z.string().nullable().optional(),
    kafka: z
      .object({
        bootstrap_servers: z.array(z.string()),
        security_protocol: z.enum([
          "PLAINTEXT",
          "SSL",
          "SASL_PLAINTEXT",
          "SASL_SSL",
        ]),
        sasl_mechanism: z.enum(["PLAIN", "SCRAM-SHA-256", "SCRAM-SHA-512"]),
      })
      .optional(),
    auth_mode: z.string().optional(),
    auth_header: z.string().optional(),
    timeout_seconds: z.number(),
    max_attempts: z.number(),
    retry_deadline_seconds: z.number(),
    max_bytes: z.number(),
  }),
  authentication_configured: z.boolean(),
  created_at: z.string(),
  updated_at: z.string(),
  deleted_at: z.string().nullable(),
});
export type Destination = z.infer<typeof destinationSchema>;
export const destinationTitles: Readonly<Record<DestinationKind, string>> = {
  kafka: "Kafka Producer",
  http: "Http API Callback",
  websocket: "WebSocket Push",
};
export function destinationAddress(row: Destination): string {
  return row.kind === "kafka"
    ? `${row.configuration.kafka?.bootstrap_servers.join(", ")} / ${row.configuration.topic}`
    : (row.configuration.url ?? "");
}
