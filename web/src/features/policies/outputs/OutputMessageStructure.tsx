/** 展示所选策略版本和投递目标的正式消息 Schema，原文和复制使用同一份内容。 */
import { useState } from "react";
import type { JsonObject, PolicyBundle } from "../../../api/contracts";
import { CodeBlock, Disclosure, Field, Select } from "../../../components/ui";
import { kafkaMessageMapping, platformSchema } from "./messageContract";

interface SchemaChoice {
  id: string;
  label: string;
  schema: JsonObject;
  platform?: boolean;
}

function messageChoices(bundle: PolicyBundle): SchemaChoice[] {
  const choices: SchemaChoice[] = [];
  const delivery = {
    id: "delivery",
    label: "策略投递目标",
    schema: platformSchema(bundle, false),
    platform: true,
  };
  const outbox = {
    id: "kafka_outbox",
    label: "既有 Kafka 结果通道",
    schema: platformSchema(bundle, true),
    platform: true,
  };
  for (const [index, output] of (bundle.outputs ?? []).entries()) {
    const schema = kafkaMessageMapping(output)?.body_schema;
    if (schema) {
      choices.push({
        id: `target:${output.id}:${index}`,
        label: [output.id, output.topic].filter(Boolean).join(" · "),
        schema,
      });
    } else if (!choices.includes(delivery)) {
      choices.push(delivery);
    }
  }
  return choices.length ? [...choices, outbox] : [outbox, delivery];
}

export function OutputMessageStructure({ bundle }: { bundle: PolicyBundle }) {
  const [selection, setSelection] = useState("");
  const choices = messageChoices(bundle);
  const current = choices.find(({ id }) => id === selection) ?? choices[0];

  return (
    <Disclosure title="输出消息结构" keepMounted={false}>
      <div className="form-stack">
        <Field label="查看通道">
          <Select
            value={current.id}
            onChange={(event) => setSelection(event.target.value)}
          >
            {choices.map(({ id, label }) => (
              <option key={id} value={id}>
                {label}
              </option>
            ))}
          </Select>
        </Field>
        <h4>消息正文 JSON Schema</h4>
        <CodeBlock
          language="json"
          text={JSON.stringify(current.schema, null, 2)}
        />
        {current.platform && Object.keys(bundle.output_schema).length > 0 && (
          <Disclosure title="业务结果（result）JSON Schema" keepMounted={false}>
            <CodeBlock
              language="json"
              text={JSON.stringify(bundle.output_schema, null, 2)}
            />
          </Disclosure>
        )}
      </div>
    </Disclosure>
  );
}
