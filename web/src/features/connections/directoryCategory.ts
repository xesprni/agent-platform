/** 只拆分管理入口；公开连接编号、修订和后端资源保持同一份。 */
import type { ConnectionKind } from "./types";
export type ConnectionCategory = "database" | "http";
export class ConnectionDirectoryCategory {
  static readonly labels: Record<ConnectionCategory, string> = {
    database: "数据库连接管理",
    http: "Http API 管理",
  };
  static base(category: ConnectionCategory): string {
    return category === "http" ? "/http-apis" : "/connections";
  }
  static fromPath(path: string): ConnectionCategory {
    return path === "/http-apis" || path.startsWith("/http-apis/")
      ? "http"
      : "database";
  }
  static isDatabase(kind: ConnectionKind): boolean {
    return [
      "sql",
      "doris",
      "postgresql",
      "sqlserver",
      "clickhouse",
      "starrocks",
      "redis",
    ].includes(kind);
  }
  static fromKind(kind: ConnectionKind): ConnectionCategory {
    return kind === "http" ? "http" : "database";
  }
  static detail(id: string, kind: ConnectionKind): string {
    return `${this.base(this.fromKind(kind))}/${encodeURIComponent(id)}`;
  }
}
