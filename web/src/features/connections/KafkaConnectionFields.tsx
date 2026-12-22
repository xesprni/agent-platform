/** Kafka 地址与协议配置；认证用户名/密码继续走只写凭据字段。 */
import { Field, Input, Select } from "../../components/ui";
import { policyConnectionConfigSchema } from "../../api/contracts";
import type { ConnectionConfig } from "./types";
export function KafkaConnectionFields({
  value,
  disabled,
  onChange,
}: {
  value: ConnectionConfig;
  disabled: boolean;
  onChange: (value: ConnectionConfig) => void;
}) {
  return (
    <>
      <Field
        label="Kafka Broker 地址"
        hint="逗号分隔 host:port，不包含用户名和密码。"
      >
        <Input
          value={(value.kafka_bootstrap_servers ?? []).join(",")}
          disabled={disabled}
          onChange={(event) =>
            onChange({
              ...value,
              kafka_bootstrap_servers: event.target.value
                .split(",")
                .map((part) => part.trim()),
            })
          }
        />
      </Field>
      <Field label="Kafka 安全协议">
        <Select
          value={value.kafka_security_protocol ?? "PLAINTEXT"}
          disabled={disabled}
          onChange={(event) =>
            onChange({
              ...value,
              kafka_security_protocol:
                policyConnectionConfigSchema.shape.kafka_security_protocol.parse(
                  event.target.value,
                ),
            })
          }
        >
          {["PLAINTEXT", "SSL", "SASL_PLAINTEXT", "SASL_SSL"].map(
            (protocol) => (
              <option key={protocol} value={protocol}>
                {protocol}
              </option>
            ),
          )}
        </Select>
      </Field>
      {value.kafka_security_protocol?.startsWith("SASL") && (
        <Field label="Kafka SASL 机制">
          <Select
            value={value.kafka_sasl_mechanism ?? "PLAIN"}
            disabled={disabled}
            onChange={(event) =>
              onChange({
                ...value,
                kafka_sasl_mechanism:
                  policyConnectionConfigSchema.shape.kafka_sasl_mechanism.parse(
                    event.target.value,
                  ),
              })
            }
          >
            {["PLAIN", "SCRAM-SHA-256", "SCRAM-SHA-512"].map((mechanism) => (
              <option key={mechanism} value={mechanism}>
                {mechanism}
              </option>
            ))}
          </Select>
        </Field>
      )}
    </>
  );
}
