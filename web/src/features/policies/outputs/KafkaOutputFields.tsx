/** 编辑当前 Kafka 目标的消息契约，历史模板仅在明确复制时进入新草稿。 */
import { useState } from "react";
import {
  kafkaOutputMappingSchema,
  type ResultOutput,
} from "../../../api/resultOutputContracts";
import { Button, Disclosure } from "../../../components/ui";
import { PolicyJsonEditor } from "../PolicyDraftInputs";
import { kafkaMessageMapping } from "./messageContract";

interface Props {
  output: ResultOutput;
  disabled: boolean;
  onChange: (value: ResultOutput) => void;
}

export function KafkaOutputFields({ output, disabled, onChange }: Props) {
  const [dirty, setDirty] = useState(false);
  const environment = output.wallet_withdraw_v1_environment;

  function apply(mapping: unknown) {
    const parsed = kafkaOutputMappingSchema.safeParse(mapping);
    if (!parsed.success) {
      const field = parsed.error.issues[0]?.path.join(".") || "kafka";
      throw new Error(
        `请检查 ${field}。映射需要 key、body 和对象类型的 body_schema。`,
      );
    }
    const next = { ...output, kafka: parsed.data };
    delete next.wallet_withdraw_v1_environment;
    onChange(next);
  }

  return (
    <Disclosure title="Kafka 消息映射" deferMount>
      {environment && (
        <p>
          此版本使用钱包提现 v1.0，消息环境为 <code>{environment}</code>。
        </p>
      )}
      {environment && !disabled && (
        <Button
          disabled={dirty}
          onClick={() => apply(kafkaMessageMapping(output))}
        >
          将此格式复制到策略映射
        </Button>
      )}
      {(!disabled || output.kafka) && (
        <>
          <p className="muted">
            key 定义消息键，body 用 $path 引用 source、result 或 event
            字段，body_schema 定义发送正文的 JSON Schema。
          </p>
          <PolicyJsonEditor
            label="Kafka 消息映射 JSON"
            value={output.kafka ?? {}}
            disabled={disabled}
            onDirtyChange={setDirty}
            onApply={apply}
          />
        </>
      )}
      {output.kafka && !disabled && (
        <Button
          disabled={dirty}
          onClick={() => {
            const next = { ...output };
            delete next.kafka;
            onChange(next);
          }}
        >
          使用平台默认消息格式
        </Button>
      )}
    </Disclosure>
  );
}
