/** 可读的协议配置详情；原始配置由调用方另外提供，不用新默认值覆盖历史事实。 */
import { MetadataList } from "../../components/ui";
import {
  connectionCapabilities,
  type ConnectionNumberField,
} from "./configuration";
import { ConnectionPresentation } from "./presentation";
import type { ConnectionConfig, ConnectionKind } from "./types";

interface ConnectionConfigurationSummaryProps {
  kind: ConnectionKind;
  config: ConnectionConfig;
}

function explicitToggle(value: boolean | undefined): string {
  if (value === undefined) return "未显式记录（采用服务端默认值）";
  return value ? "开启" : "关闭";
}

function historicalNumber(
  config: ConnectionConfig,
  field: ConnectionNumberField,
): number | string {
  const value = config[field.key];
  if (value === undefined) return "未显式记录（采用服务端默认值）";
  if (value === null) return "自动继承";
  return value;
}

/** 只投影公开地址，不拼接或读取凭据。 */
export function connectionEndpoint(
  kind: ConnectionKind,
  config: ConnectionConfig,
): string {
  if (kind === "http") return config.base_url || "未记录地址";
  if (kind === "kafka")
    return config.kafka_bootstrap_servers?.join("、") || "未记录 Broker";
  return `${config.host || "未记录主机"}${config.port ? `:${config.port}` : ""}`;
}

export function ConnectionConfigurationSummary({
  kind,
  config,
}: ConnectionConfigurationSummaryProps) {
  const capabilities = connectionCapabilities[kind];
  return (
    <div className="connection-configuration-summary">
      <header className="connection-protocol-summary">
        <strong>
          {ConnectionPresentation.kind(kind, config.doris_version)} 公开参数
        </strong>
        <p>{capabilities.description}</p>
      </header>
      <section
        className="connection-configuration-section"
        aria-label="连接目标"
      >
        <h2>连接目标</h2>
        <MetadataList
          items={[
            { label: "地址", value: connectionEndpoint(kind, config) },
            ...(kind === "doris"
              ? [
                  {
                    label: "Doris 版本",
                    value: config.doris_version ?? "版本未声明",
                  },
                ]
              : []),
            ...([
              "sql",
              "doris",
              "postgresql",
              "sqlserver",
              "starrocks",
              "clickhouse",
            ].includes(kind)
              ? [{ label: "默认数据库", value: config.database || "未设置" }]
              : []),
            ...(kind === "redis"
              ? [
                  {
                    label: "Redis 数据库编号",
                    value: config.redis_database ?? "采用服务端默认值",
                  },
                ]
              : []),
            {
              label: kind === "kafka" ? "安全协议" : "TLS 校验",
              value:
                kind === "kafka"
                  ? (config.kafka_security_protocol ?? "采用服务端默认值")
                  : explicitToggle(config.tls),
            },
            ...(config.ca_file
              ? [{ label: "自定义 CA 路径", value: config.ca_file }]
              : []),
          ]}
        />
      </section>
      {capabilities.groups.map((group) => (
        <section
          key={group.title}
          className="connection-configuration-section"
          aria-label={group.title}
        >
          <h2>{group.title}</h2>
          <p>{group.description}</p>
          <MetadataList
            items={[
              ...group.fields.map((field) => ({
                label: field.label,
                value: historicalNumber(config, field),
              })),
              ...(group.prePing
                ? [
                    {
                      label: "借用前检测（pre-ping）",
                      value: explicitToggle(config.pool_pre_ping),
                    },
                  ]
                : []),
            ]}
          />
        </section>
      ))}
    </div>
  );
}
