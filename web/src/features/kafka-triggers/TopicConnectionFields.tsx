/** Kafka 在 Topic 内直接配置，不从数据库资源目录选取。 */
import { Field, Input, Select, Textarea, Toggle } from "../../components/ui";
import {
  initialPositionSchema,
  TriggerPresentation,
  type TriggerDraft,
} from "./types";
import { kafkaTriggerConstraints } from "../../api/generated/kafkaTriggerConstraints";
import {
  topicSourceSchema,
  type KafkaConnectionDraft,
  type TopicSource,
} from "./directTopicContracts";

export function TopicConnectionFields({
  value,
  source,
  draft,
  attempted,
  errors,
  topicError,
  initialPositionError,
  onChange,
  onDraftChange,
}: {
  value: KafkaConnectionDraft;
  source?: TopicSource;
  draft: TriggerDraft;
  attempted: boolean;
  errors: Record<string, string>;
  topicError?: string;
  initialPositionError?: string;
  onChange: (value: KafkaConnectionDraft) => void;
  onDraftChange: (draft: TriggerDraft) => void;
}) {
  const active = Boolean(source?.enabled_routes);
  const sasl = value.securityProtocol.startsWith("SASL");
  const authEditable =
    !source?.authentication_configured ||
    !source.security_protocol.startsWith("SASL") ||
    value.replaceCredential;
  return (
    <>
      <Field
        label="Kafka Broker 地址"
        error={attempted ? errors.brokers : undefined}
        hint="多个地址使用逗号或换行分隔，例如 kafka-1:9092、kafka-2:9092。"
      >
        <Textarea
          value={value.brokers}
          rows={3}
          maxLength={10_260}
          disabled={active || source?.has_consumed}
          placeholder="kafka-1:9092&#10;kafka-2:9092"
          onChange={(event) =>
            onChange({ ...value, brokers: event.target.value })
          }
        />
      </Field>
      <div className="kafka-trigger-grid">
        <Field label="安全协议">
          <Select
            value={value.securityProtocol}
            disabled={active}
            onChange={(event) =>
              onChange({
                ...value,
                securityProtocol:
                  topicSourceSchema.shape.security_protocol.parse(
                    event.target.value,
                  ),
                username: "",
                password: "",
                replaceCredential: false,
              })
            }
          >
            <option value="PLAINTEXT">PLAINTEXT（无认证）</option>
            <option value="SSL">SSL（TLS）</option>
            <option value="SASL_PLAINTEXT">
              SASL_PLAINTEXT（用户名/密码）
            </option>
            <option value="SASL_SSL">SASL_SSL（TLS + 用户名/密码）</option>
          </Select>
        </Field>
        {sasl && (
          <Field label="SASL 认证机制">
            <Select
              value={value.saslMechanism}
              disabled={active}
              onChange={(event) =>
                onChange({
                  ...value,
                  saslMechanism: topicSourceSchema.shape.sasl_mechanism.parse(
                    event.target.value,
                  ),
                })
              }
            >
              <option value="PLAIN">PLAIN</option>
              <option value="SCRAM-SHA-256">SCRAM-SHA-256</option>
              <option value="SCRAM-SHA-512">SCRAM-SHA-512</option>
            </Select>
          </Field>
        )}
        <Field label="Topic" error={topicError}>
          <Input
            value={draft.topic}
            readOnly={Boolean(source)}
            maxLength={kafkaTriggerConstraints.topicMaxLength}
            placeholder="例如 risk-events"
            onChange={(event) =>
              onDraftChange({ ...draft, topic: event.target.value })
            }
          />
        </Field>
        <Field
          label="消费组"
          hint="用于实际 Kafka 消费；平台内需唯一，保存后沿用原消费位点。"
          error={attempted ? errors.consumerGroup : undefined}
        >
          <Input
            value={value.consumerGroup}
            readOnly={Boolean(source)}
            maxLength={200}
            placeholder="例如 risk-workflow-consumer"
            onChange={(event) =>
              onChange({ ...value, consumerGroup: event.target.value })
            }
          />
        </Field>
      </div>
      {sasl && (
        <>
          {source?.authentication_configured &&
            source.security_protocol.startsWith("SASL") && (
              <Toggle
                label="更新 Kafka 认证信息"
                checked={value.replaceCredential}
                disabled={active}
                onCheckedChange={(replaceCredential) =>
                  onChange({
                    ...value,
                    replaceCredential,
                    username: "",
                    password: "",
                  })
                }
                description="认证信息已配置，不回显；未选择更新时保留原凭据。"
              />
            )}
          <div className="kafka-trigger-grid">
            <Field
              label="SASL 用户名"
              error={attempted ? errors.username : undefined}
            >
              <Input
                autoComplete="off"
                disabled={active || !authEditable}
                maxLength={512}
                value={value.username}
                onChange={(event) =>
                  onChange({ ...value, username: event.target.value })
                }
              />
            </Field>
            <Field
              label="SASL 密码"
              error={attempted ? errors.password : undefined}
            >
              <Input
                type="password"
                autoComplete="new-password"
                disabled={active || !authEditable}
                maxLength={4096}
                value={value.password}
                onChange={(event) =>
                  onChange({ ...value, password: event.target.value })
                }
              />
            </Field>
          </div>
        </>
      )}
      {source ? (
        <p className="kafka-trigger-note">
          消费起点：
          {TriggerPresentation.initialPositions[source.initial_position]}。Topic
          与消费组保持固定，沿用原消费位点。
          {active
            ? "请先停止此 Topic 的全部路由，再修改连接或认证。"
            : source.has_consumed
              ? "已有消费数据，地址保持固定；认证可在此更新。"
              : "连接和认证可在此直接修改。"}
        </p>
      ) : (
        <Field
          label="首次消费起点"
          error={initialPositionError}
          hint="首次启动按此位置消费；以后沿用消费组已提交的位置。"
        >
          <Select
            value={draft.initialPosition}
            onChange={(event) =>
              onDraftChange({
                ...draft,
                initialPosition: event.target.value
                  ? initialPositionSchema.parse(event.target.value)
                  : "",
              })
            }
          >
            <option value="">请明确选择消费起点</option>
            {Object.entries(TriggerPresentation.initialPositions).map(
              ([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ),
            )}
          </Select>
        </Field>
      )}
    </>
  );
}
