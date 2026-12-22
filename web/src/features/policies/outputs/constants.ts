/** 输出编辑默认值和展示映射；最终契约由服务端发布校验。 */
import type {
  ResultOutput,
  RedisOutput,
} from "../../../api/resultOutputContracts";
import { outputContractDefaults } from "../../../api/generated/outputDefaults";
export class OutputEditorDefaults {
  static readonly maxTargets = outputContractDefaults.max_targets;
  static readonly kinds = {
    kafka: "Kafka Producer 推送",
    http: "Http API Callback",
    websocket: "WebSocket Push",
    redis: "Redis",
    mysql: "MySQL 结果表",
  };
  static readonly types = {
    string: "String · 单值",
    hash: "Hash · 字段映射",
    list: "List · 追加",
    set: "Set · 成员",
    zset: "Sorted Set · 成员与分数",
    stream: "Stream · 事件字段",
  };
  static readonly sources = {
    UNKNOWN: "历史未知",
    HTTP: "HTTP",
    KAFKA: "Kafka",
    SCHEDULE: "计划",
    REPROCESS: "重新处理",
    WEBSOCKET: "WebSocket",
  };
  static readonly statuses = {
    SUCCEEDED: "成功",
    FAILED: "失败",
    TIMED_OUT: "超时",
    CANCELLED: "取消",
  };
  static redis(): RedisOutput {
    return structuredClone(outputContractDefaults.redis);
  }
  static output(kind: ResultOutput["kind"]): ResultOutput {
    return {
      ...outputContractDefaults.result,
      sources: [...outputContractDefaults.result.sources],
      statuses: [...outputContractDefaults.result.statuses],
      id: `output-${crypto.randomUUID().slice(0, 8)}`,
      kind,
      ...(["kafka", "http", "websocket"].includes(kind)
        ? { destination_id: "" }
        : kind === "redis"
          ? { connection_ref: "" }
          : {}),
      ...(kind === "redis" ? { redis: this.redis() } : {}),
    };
  }
}
