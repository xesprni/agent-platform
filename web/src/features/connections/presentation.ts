/** 数据连接阅读名称；协议值仍使用sql/doris/http，不改变实际连接类型。 */
import type { ConnectionConfig, ConnectionKind } from "./types";

export class ConnectionPresentation {
  static readonly kindLabels: Readonly<Record<ConnectionKind, string>> = {
    sql: "MySQL",
    postgresql: "PostgreSQL",
    sqlserver: "SQL Server",
    clickhouse: "ClickHouse",
    starrocks: "StarRocks",
    doris: "Doris",
    http: "HTTP API",
    redis: "Redis",
    kafka: "Kafka",
  };

  static kind(
    value: ConnectionKind,
    dorisVersion?: ConnectionConfig["doris_version"],
  ): string {
    if (value === "doris") {
      if (dorisVersion === 2) return "Doris 2";
      if (dorisVersion === 4) return "Doris 4";
      return "Doris（版本未声明）";
    }
    return this.kindLabels[value];
  }
}
