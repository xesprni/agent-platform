/** 连接管理边界：公开配置可编辑，凭据始终单向输入，不从详情回填。 */
import { z } from "zod";
import {
  connectionSchema,
  policyConnectionConfigSchema,
} from "../../api/contracts";
export const connectionDetailSchema = connectionSchema.extend({
  id: z.string().min(1),
  config: policyConnectionConfigSchema,
  revision: z.number().int(),
  credential_generation: z.number().int(),
  credential_revisions: z.array(z.number()).nullable().optional(),
  enabled: z.boolean(),
  deleted_at: z.string().nullable().optional(),
});
export type ConnectionDetail = z.infer<typeof connectionDetailSchema>;
export type ConnectionConfig = z.infer<typeof policyConnectionConfigSchema>;
export type ConnectionKind = ConnectionDetail["kind"];
export interface CredentialDraft {
  username: string;
  password: string;
  token: string;
}
export class ConnectionDefaults {
  static readonly dorisVersion = 4;
  static readonly dorisPort = 9030;
  static readonly mysqlPort = 3306;
  static readonly postgresqlPort = 5432;
  static readonly sqlserverPort = 1433;
  static readonly redisPort = 6379;
  static readonly kafkaPort = 9092;
  static readonly credential: CredentialDraft = {
    username: "",
    password: "",
    token: "",
  };
  static readonly config: ConnectionConfig = {
    host: "",
    port: ConnectionDefaults.dorisPort,
    database: "",
    tls: true,
    pool_size: 5,
    max_overflow: 0,
    pool_timeout_seconds: 5,
    connect_timeout_seconds: 5,
    read_timeout_seconds: 10,
    pool_recycle_seconds: 1800,
    pool_pre_ping: true,
    keepalive_expiry_seconds: 5,
    source_max_connections: 200,
    source_max_concurrency: 200,
    drain_timeout_seconds: 30,
  };
  /** 仅用于新建表单，历史配置缺少版本时不回填此默认值。 */
  static readonly newDorisConfig: ConnectionConfig = {
    ...ConnectionDefaults.config,
    doris_version: ConnectionDefaults.dorisVersion,
  };
  /** HTTP 不使用端口字段；SQL 和 Doris 新建时分别使用协议默认值。 */
  static portFor(kind: ConnectionKind): number {
    if (kind === "clickhouse") return 8443;
    if (kind === "starrocks") return 9030;
    if (kind === "postgresql") return this.postgresqlPort;
    if (kind === "sqlserver") return this.sqlserverPort;
    if (kind === "redis") return this.redisPort;
    if (kind === "kafka") return this.kafkaPort;
    return kind === "sql" ? this.mysqlPort : this.dorisPort;
  }
}
export function credentialBody(kind: ConnectionKind, value: CredentialDraft) {
  return kind === "http"
    ? { headers: { Authorization: `Bearer ${value.token}` } }
    : { username: value.username, password: value.password };
}
