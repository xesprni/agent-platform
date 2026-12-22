/** 连接器能力目录：界面分组与提交投影共用已知字段，未知扩展交由服务端校验。 */
import { policyConnectionConfigSchema } from "../../api/contracts";
import {
  ConnectionDefaults,
  type ConnectionConfig,
  type ConnectionKind,
} from "./types";

type ConfigKey = keyof typeof policyConnectionConfigSchema.shape;
export type ConnectionNumberKey = {
  [Key in ConfigKey]: NonNullable<ConnectionConfig[Key]> extends number
    ? Key
    : never;
}[ConfigKey];
export interface ConnectionNumberField {
  key: ConnectionNumberKey;
  label: string;
  min: number;
  max: number;
  help: string;
  optional?: boolean;
  integer?: boolean;
}
export interface ConnectionParameterGroup {
  title: string;
  description: string;
  fields: readonly ConnectionNumberField[];
  /** 此组包含 SQL 借用前检测开关，不通过展示标题判断能力。 */
  prePing?: boolean;
}
interface ConnectionCapabilities {
  description: string;
  groups: readonly ConnectionParameterGroup[];
  configKeys: readonly ConfigKey[];
}

class ParameterFields {
  static readonly connect: ConnectionNumberField = {
    key: "connect_timeout_seconds",
    label: "建连超时（秒）",
    min: 0.001,
    max: 120,
    help: "限制建立源端连接的等待时间；Kafka 包含生产者初始化。",
  };
  static readonly read: ConnectionNumberField = {
    key: "read_timeout_seconds",
    label: "读取超时（秒）",
    min: 0.001,
    max: 300,
    help: "限制等待来源返回数据的时间；Kafka 使用此值约束 Broker 请求超时。",
  };
  static readonly wait: ConnectionNumberField = {
    key: "pool_timeout_seconds",
    label: "等待池/并发额度（秒）",
    min: 0.001,
    max: 120,
    help: "等待平台租约和来源并发额度的上限；HTTP 同时约束连接池等待。",
  };
  static readonly source: readonly ConnectionNumberField[] = [
    {
      key: "source_max_connections",
      label: "来源总连接上限（每进程）",
      min: 1,
      max: 1000,
      integer: true,
      help: "此连接各修订、凭据代次及用途共用预算；多实例须按部署规划分配。",
    },
    {
      key: "source_max_concurrency",
      label: "来源请求并发（每进程）",
      min: 1,
      max: 1000,
      integer: true,
      help: "此连接跨修订共用的请求并发上限，不等于驱动连接池大小。",
    },
    {
      key: "drain_timeout_seconds",
      label: "旧池排空期限（秒）",
      min: 0.001,
      max: 300,
      help: "撤换后的旧池超过此期限会取消仍持有租约的任务，资源清理后才释放额度。",
    },
  ];
}

const transportKeys: readonly ConfigKey[] = [
  "connect_timeout_seconds",
  "read_timeout_seconds",
  "pool_timeout_seconds",
  "source_max_connections",
  "source_max_concurrency",
  "drain_timeout_seconds",
];
const poolKeys: readonly ConfigKey[] = ["pool_size", "max_overflow"];
const endpointKeys: readonly ConfigKey[] = ["host", "port", "tls", "ca_file"];
const sourceGroup: ConnectionParameterGroup = {
  title: "来源额度与排空",
  description: "同一来源的各修订共享每进程预算。",
  fields: ParameterFields.source,
};
const timeoutGroup: ConnectionParameterGroup = {
  title: "超时预算",
  description: "分别约束源端 I/O 与平台额度等待。",
  fields: [ParameterFields.connect, ParameterFields.read, ParameterFields.wait],
};
const sqlCapabilities: ConnectionCapabilities = {
  description:
    "MySQL 协议使用独立连接池，可按负载调整容量、借用前检测和回收周期。",
  configKeys: [
    ...transportKeys,
    ...poolKeys,
    ...endpointKeys,
    "database",
    "pool_recycle_seconds",
    "pool_pre_ping",
  ],
  groups: [
    {
      title: "SQL 连接池",
      description: "基础池保持常驻连接；额外连接只在负载增加时使用。",
      fields: [
        {
          key: "pool_size",
          label: "基础池连接数",
          min: 1,
          max: 100,
          integer: true,
          help: "基础连接池容量，与额外连接合计受来源预算限制。",
        },
        {
          key: "max_overflow",
          label: "额外连接数",
          min: 0,
          max: 100,
          integer: true,
          help: "基础池满后允许临时增加的连接数；0 表示不扩容。",
        },
      ],
    },
    timeoutGroup,
    {
      title: "SQL 生命周期",
      description: "适用于 SQL 协议数据库，防止复用失效连接。",
      prePing: true,
      fields: [
        {
          key: "pool_recycle_seconds",
          label: "SQL 连接回收周期（秒）",
          min: 30,
          max: 86400,
          integer: true,
          help: "超过此年龄的连接在下次借用时重建，不中断正在执行的 SQL。",
        },
      ],
    },
    sourceGroup,
  ],
};

/** 类型专属字段以实际工厂消费为准；Kafka 的池字段表达平台租约预算。 */
export const connectionCapabilities: Readonly<
  Record<ConnectionKind, ConnectionCapabilities>
> = {
  sql: sqlCapabilities,
  starrocks: {
    ...sqlCapabilities,
    description:
      "StarRocks 使用 MySQL 协议（默认9030），支持连接测试和流程只读取数。",
  },
  clickhouse: {
    description:
      "ClickHouse 使用 HTTP(S) 协议，HTTPS通常为8443，HTTP通常为8123；流程查询参数使用 {name:Type}，账号须具备只读权限。",
    configKeys: [
      ...transportKeys,
      ...poolKeys,
      ...endpointKeys,
      "database",
      "keepalive_expiry_seconds",
    ],
    groups: [timeoutGroup, sourceGroup],
  },
  postgresql: {
    ...sqlCapabilities,
    description: "PostgreSQL 使用独立连接池，支持凭据测试和流程只读取数。",
  },
  sqlserver: {
    ...sqlCapabilities,
    configKeys: sqlCapabilities.configKeys.filter((key) => key !== "ca_file"),
    description:
      "SQL Server 使用 mssql+aioodbc 与 ODBC Driver 18，支持凭据测试和流程只读取数，不开放账号执行。",
  },
  doris: {
    ...sqlCapabilities,
    configKeys: [...sqlCapabilities.configKeys, "doris_version"],
    description:
      "Doris 通过 MySQL 协议复用连接池；权限与可执行能力仍由数据库账号决定。",
  },
  http: {
    description:
      "HTTP 使用独立的传输连接与保活设置。留空的容量字段沿用兼容基础额度，写入超时继承读取预算。",
    configKeys: [
      ...transportKeys,
      ...poolKeys,
      "base_url",
      "tls",
      "ca_file",
      "http_max_connections",
      "http_max_keepalive_connections",
      "keepalive_expiry_seconds",
      "write_timeout_seconds",
    ],
    groups: [
      {
        title: "HTTP 传输与保活",
        description: "控制同时使用的连接数，以及空闲连接的保留数量和时间。",
        fields: [
          {
            key: "http_max_connections",
            label: "HTTP 最大连接数（空值继承基础+额外）",
            min: 1,
            max: 200,
            optional: true,
            integer: true,
            help: "显式设置时覆盖下方兼容基础额度；留空使用基础与额外之和。",
          },
          {
            key: "http_max_keepalive_connections",
            label: "HTTP 空闲保活连接数（空值继承基础）",
            min: 0,
            max: 200,
            optional: true,
            integer: true,
            help: "留空取兼容基础额度与总连接数的较小值；显式值不能超过总连接数。",
          },
          {
            key: "keepalive_expiry_seconds",
            label: "HTTP 保活有效期（秒）",
            min: 0.001,
            max: 3600,
            help: "超过此空闲时间的连接不再复用。",
          },
          {
            key: "write_timeout_seconds",
            label: "HTTP 写入超时（秒，空值继承读取）",
            min: 0.001,
            max: 300,
            optional: true,
            help: "约束发送请求内容的等待时间；留空采用读取超时。",
          },
        ],
      },
      timeoutGroup,
      {
        title: "兼容容量基线",
        description: "仅在 HTTP 容量项留空时提供默认值；已填写的容量优先生效。",
        fields: [
          {
            key: "pool_size",
            label: "HTTP 兼容基础额度",
            min: 1,
            max: 100,
            integer: true,
            help: "未显式设置 HTTP 空闲保活数时使用此基线。",
          },
          {
            key: "max_overflow",
            label: "HTTP 兼容额外额度",
            min: 0,
            max: 100,
            integer: true,
            help: "未显式设置 HTTP 最大连接数时，与基础额度相加。",
          },
        ],
      },
      sourceGroup,
    ],
  },
  redis: {
    description:
      "Redis 使用连接总容量限制访问，并分别设置建连超时、读取超时与来源并发预算。",
    configKeys: [
      ...transportKeys,
      ...poolKeys,
      ...endpointKeys,
      "redis_database",
    ],
    groups: [
      {
        title: "Redis 连接容量",
        description: "总连接上限为基础与额外额度之和。",
        fields: [
          {
            key: "pool_size",
            label: "Redis 基础连接额度",
            min: 1,
            max: 100,
            integer: true,
            help: "与额外额度共同决定 Redis 总连接上限，不代表常驻连接数。",
          },
          {
            key: "max_overflow",
            label: "Redis 额外连接额度",
            min: 0,
            max: 100,
            integer: true,
            help: "计入 Redis 总连接上限，0 表示只使用基础额度。",
          },
        ],
      },
      timeoutGroup,
      sourceGroup,
    ],
  },
  kafka: {
    description:
      "Kafka 复用生产者，平台租约额度限制并行操作，不代表 Broker TCP 连接数。发送采用幂等保护，并等待同步副本确认。",
    configKeys: [
      ...transportKeys,
      ...poolKeys,
      "ca_file",
      "kafka_bootstrap_servers",
      "kafka_security_protocol",
      "kafka_sasl_mechanism",
    ],
    groups: [
      {
        title: "Kafka 租约额度",
        description: "基础与额外额度合计限制同一生产者的并行平台操作。",
        fields: [
          {
            key: "pool_size",
            label: "Kafka 基础租约额度",
            min: 1,
            max: 100,
            integer: true,
            help: "与额外额度相加后限制同一生产者的并行平台操作。",
          },
          {
            key: "max_overflow",
            label: "Kafka 额外租约额度",
            min: 0,
            max: 100,
            integer: true,
            help: "计入平台租约总数，0 表示只使用基础额度。",
          },
        ],
      },
      timeoutGroup,
      sourceGroup,
    ],
  },
};

/** 只清理已知且不适用的协议字段；不改写未知扩展，也不修改传入草稿。 */
export function applicableConnectionConfig(
  kind: ConnectionKind,
  config: ConnectionConfig,
): ConnectionConfig {
  const result = { ...config };
  const applicable = new Set<ConfigKey>(
    connectionCapabilities[kind].configKeys,
  );
  for (const key of policyConnectionConfigSchema.keyof().options) {
    if (!applicable.has(key)) delete result[key];
  }
  return result;
}

/** 应用当前协议 JSON 时保留其他协议已知草稿；当前字段和扩展键允许显式删除。 */
export function mergeConnectionConfigDraft(
  kind: ConnectionKind,
  current: ConnectionConfig,
  applied: ConnectionConfig,
): ConnectionConfig {
  const preserved = { ...current };
  for (const key of Object.keys(applicableConnectionConfig(kind, current)))
    delete preserved[key];
  return { ...preserved, ...applied };
}

/** 数字字段默认值来自现有公开默认配置，不创建第二套运行预算。 */
export function connectionNumberValue(
  config: ConnectionConfig,
  field: ConnectionNumberField,
): number | "" {
  return (
    config[field.key] ??
    (field.optional ? "" : ConnectionDefaults.config[field.key]) ??
    ""
  );
}
